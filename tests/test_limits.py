"""资源限额的测试（NFR-LIM-10 / NFR-LIM-11 / NFR-ISO-3）。

测的是**掐杀行为**而不是配置值：限额命中时必须有明确的失败原因，
且服务侧不能被拖垮。
"""

from __future__ import annotations

import resource
import subprocess
import sys
import time
from pathlib import Path

import pytest

from pumice.errors import ParseError
from pumice.kernel.limits import (
    GIB,
    MemoryWatchdog,
    ResourceLimitExceeded,
    apply_cpu_limit,
    cgroup_available,
    process_rss_bytes,
)
from pumice.kernel.runner import Kernel, KernelConfig

#: 吃内存的测试插件：分配远超限额再触碰，逼出 OOM 路径。
_MEMORY_HOG_SOURCE = """
from pumice.plugins.base import PageResult
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock


def parse(data, ctx):
    ballast = []
    for _ in range(400):
        ballast.append(bytearray(32 * 1024 * 1024))
    return [PageResult(page_number=0, blocks=(TextBlock(page_number=0, text="done", char_start=0, char_end=4, char_basis="page_text"),), engine_id="hog")]


register(
    PluginSpec(
        name="hog-plugin",
        formats=frozenset({"txt"}),
        license_id="MIT",
        handler=parse,
        egress=(),
    )
)
"""


def _spawn_sleeper() -> subprocess.Popen[bytes]:
    """起一个会一直睡的子进程（自成会话/进程组），用于测监视器与杀组。

    用 ``start_new_session`` 而非 ``process_group``：受限沙箱会拒 setpgid
    （内核 runner 里也有同样的回退路径）。
    """
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def test_rss_of_a_live_process_is_readable() -> None:
    proc = _spawn_sleeper()
    try:
        time.sleep(0.3)
        assert process_rss_bytes(proc.pid) > 0
    finally:
        proc.kill()
        proc.wait(timeout=5)


def test_rss_of_a_dead_process_is_zero_not_an_error() -> None:
    proc = _spawn_sleeper()
    proc.kill()
    proc.wait(timeout=5)
    assert process_rss_bytes(proc.pid) == 0


def test_watchdog_kills_the_process_group_when_rss_exceeds_cap() -> None:
    """NFR-ISO-3：内存超限由外部监视器 SIGKILL，而不是宿主 OOM。"""
    proc = _spawn_sleeper()
    watchdog = MemoryWatchdog(proc.pid, cap_bytes=1, interval_s=0.05)
    try:
        watchdog.start()
        deadline = time.time() + 10
        while time.time() < deadline and not watchdog.killed:
            time.sleep(0.05)
        assert watchdog.killed
        # 整个进程组都要死
        deadline = time.time() + 10
        while time.time() < deadline and proc.poll() is None:
            time.sleep(0.05)
        assert proc.poll() is not None
    finally:
        watchdog.stop()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_watchdog_check_raises_with_limit_details() -> None:
    """限额命中必须带上 limit/observed/cap/kill_method，不能只说「失败」。"""
    proc = _spawn_sleeper()
    try:
        watchdog = MemoryWatchdog(proc.pid, cap_bytes=1, interval_s=10.0)
        with pytest.raises(ResourceLimitExceeded) as excinfo:
            watchdog.check()
        error = excinfo.value
        assert error.limit == "memory"
        assert error.cap == 1
        assert error.observed > 1
        assert error.kill_method == "rss-monitor"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_watchdog_does_not_kill_a_process_under_the_cap() -> None:
    proc = _spawn_sleeper()
    watchdog = MemoryWatchdog(proc.pid, cap_bytes=GIB, interval_s=0.05)
    try:
        watchdog.start()
        time.sleep(0.5)
        assert not watchdog.killed
        assert proc.poll() is None
    finally:
        watchdog.stop()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_cpu_rlimit_terminates_a_cpu_bound_process() -> None:
    """NFR-LIM-10：RLIMIT_CPU 超限后内核发 SIGXCPU 终止进程。"""
    script = "import resource\nresource.setrlimit(resource.RLIMIT_CPU,(1,1))\nx=0\nwhile True: x+=1"
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode != 0


def test_apply_cpu_limit_is_a_noop_when_disabled() -> None:
    before = resource.getrlimit(resource.RLIMIT_CPU)
    apply_cpu_limit(0)
    assert resource.getrlimit(resource.RLIMIT_CPU) == before


def test_apply_cpu_limit_sets_the_soft_limit() -> None:
    """限额在子进程内设——这里用独立进程验，避免影响测试进程自己。"""
    script = (
        "import resource, sys\n"
        "sys.path.insert(0, %r)\n"
        "from pumice.kernel.limits import apply_cpu_limit\n"
        "apply_cpu_limit(7)\n"
        "print(resource.getrlimit(resource.RLIMIT_CPU)[0])\n"
    ) % str(Path(__file__).resolve().parent.parent / "src")
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "7"


def test_cgroup_probe_does_not_raise_on_any_platform() -> None:
    """cgroup 探测在无 cgroup 的宿主上必须安全返回 False，不能抛。"""
    assert isinstance(cgroup_available(), bool)


def test_kernel_reports_memory_limit_exceeded(tmp_path: Path, monkeypatch) -> None:
    """限额命中时内核要给出明确的错误码，而不是笼统的 internal。"""
    module_dir = tmp_path / "plugins"
    module_dir.mkdir()
    (module_dir / "hog_plugin.py").write_text(_MEMORY_HOG_SOURCE, encoding="utf-8")
    sample = tmp_path / "hog.txt"
    sample.write_text("trigger\n", encoding="utf-8")

    monkeypatch.setenv("PYTHONPATH", str(module_dir))
    monkeypatch.setenv("PUMICE_PLUGIN_MODULES", "hog_plugin")

    kernel = Kernel(
        KernelConfig(
            timeout_s=60.0,
            memory_limit_bytes=256 * 1024 * 1024,
            monitor_interval_s=0.05,
        )
    )
    with pytest.raises(Exception) as excinfo:
        kernel.parse("txt", "hog-plugin", sample)
    # 断言异常本身就是 `ParseError` 且码正确——只查文字会被
    # `ValueError("未知错误码 'memory_limit'")` 的文案蒙混过关（以前就发生过）。
    error = excinfo.value
    assert isinstance(error, ParseError), f"应抛 ParseError，实际 {type(error)}"
    assert error.code == "memory_limit", f"错误码应保留 memory_limit，实际 {error.code!r}"
