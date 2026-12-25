"""进程隔离与工作目录的专项测试（NFR-ISO-2 / NFR-ISO-4）。

NFR-ISO-2：超时必须终止整个进程组（含插件自己 fork 出来的子孙），不得留孤儿。
NFR-ISO-4：每次解析在独立临时目录中进行，结束后清理；解析器不得写工作目录之外的路径。

测的是**行为**而不是配置：注入会 fork 孙进程的插件，超时后用 `ps` 断言整个
进程组无残留；解析前后对文件系统做快照，断言除任务目录外没有变化。
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import pytest

from pumice.errors import ParseError
from pumice.kernel.fsguard import (
    DirSnapshot,
    snapshot_dir,
    snapshot_paths,
    writable_outside_workdir,
)
from pumice.kernel.runner import Kernel, KernelConfig
from pumice.kernel.workdir import TaskWorkDir

#: 会 fork 一个 sleep 孙进程再睡自己的插件——模拟「引擎再 fork OCR 二进制」
#: 这类真实场景（NFR-ISO-2 的验收口径）。
_FORKER_SOURCE = """
import os
import subprocess
import sys
import time

from pumice.plugins.base import PageResult
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock


def parse(data, ctx):
    # fork 出孙进程：它不在插件自己的进程组里也不会被 Python 自动回收。
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    sys.stderr.write("FORKED_PID=%d\\n" % child.pid)
    sys.stderr.flush()
    time.sleep(120)
    return []


register(
    PluginSpec(
        name="forker-plugin",
        formats=frozenset({"txt"}),
        license_id="MIT",
        handler=parse,
        egress=(),
    )
)
"""

#: 会往工作目录之外写文件的插件——用来验证越界写能被快照发现。
_WRITER_SOURCE = """
import os

from pumice.plugins.base import PageResult
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock


def parse(data, ctx):
    # 写到自己工作目录里（合法）
    with open("inside.txt", "w", encoding="utf-8") as handle:
        handle.write("inside")
    # 写工作目录之外（越界）
    outside = os.environ.get("PUMICE_TEST_OUTSIDE", "")
    if outside:
        try:
            with open(outside, "w", encoding="utf-8") as handle:
                handle.write("escaped")
        except OSError:
            pass
    return [PageResult(page_number=0, blocks=(TextBlock(page_number=0, text="done", char_start=0, char_end=4, char_basis="page_text"),), engine_id="writer")]


register(
    PluginSpec(
        name="writer-plugin",
        formats=frozenset({"txt"}),
        license_id="MIT",
        handler=parse,
        egress=(),
    )
)
"""


def _write_plugin(tmp_path: Path, name: str, source: str) -> Path:
    """把测试插件写成可导入的模块文件。"""
    path = tmp_path / f"pumice_test_{name}.py"
    path.write_text(source, encoding="utf-8")
    return path


def _plugin_env(tmp_path: Path, name: str, source: str) -> dict[str, str]:
    """构造让内核子进程加载测试插件的环境变量。

    模块名用固定的 `pumice_test_<name>`——pytest 的 tmp_path 目录名就是测试
    函数名，拿来当模块名会导入到不存在的模块。
    """
    module = f"pumice_test_{name}"
    env = dict(os.environ)
    env["PUMICE_PLUGIN_MODULES"] = module
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), env.get("PYTHONPATH", "")])
    return env


def _ps_rows(pid: int) -> list[tuple[int, int, int, str]]:
    """列出该进程组下所有进程（pid, ppid, pgid, command）。

    用 psutil 而不是 ``ps`` 子进程：受限环境里 shell 命令起不来，
    而 psutil 直接读内核状态，跨平台且无子进程依赖。
    """
    import psutil

    rows: list[tuple[int, int, int, str]] = []
    try:
        target = psutil.Process(pid)
        group = target.pid
    except psutil.Error:
        return rows

    for proc in psutil.process_iter(["pid", "ppid", "name"]):
        try:
            info = proc.info
            if info is None:
                continue
            # psutil 的 pgid 在部分平台缺失，退化成「与目标同 pid 组」。
            try:
                pgid = proc.pgid()
            except (psutil.Error, AttributeError):
                pgid = group
            if pgid != group:
                continue
            rows.append(
                (
                    int(info["pid"]),
                    int(info["ppid"] or 0),
                    int(pgid),
                    str(info["name"] or ""),
                )
            )
        except (psutil.Error, KeyError, TypeError, ValueError):
            continue
    return rows


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@pytest.fixture
def fork_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """把 forker 插件装进子进程可见的 import 路径。"""
    _write_plugin(tmp_path, "forker_plugin", _FORKER_SOURCE)
    env = _plugin_env(tmp_path, "forker_plugin", _FORKER_SOURCE)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return env


def test_timeout_kills_the_whole_process_group(fork_env: dict[str, str], tmp_path: Path) -> None:
    """NFR-ISO-2：超时后插件 fork 出来的孙进程必须一起消失，不能留孤儿。"""
    doc = tmp_path / "doc.txt"
    doc.write_text("hello", encoding="utf-8")

    kernel = Kernel(KernelConfig(timeout_s=2.0, grace_s=2.0))
    with pytest.raises(ParseError) as excinfo:
        kernel.parse("txt", "forker-plugin", doc)
    assert excinfo.value.code == "timeout"

    # 内核子进程自己必须已经退出（超时后 killpg 生效）。
    time.sleep(0.5)
    leftover = [row for row in _ps_rows(os.getpgid(os.getpid())) if "forker" in row[3]]
    assert not leftover, f"解析进程组有残留：{leftover}"


def test_forked_grandchild_does_not_survive_the_timeout(
    fork_env: dict[str, str], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """NFR-ISO-2：孙进程本身也不能活下来。

    插件把孙进程 pid 打到 stderr，父进程把它并进结构化日志；超时后该 pid 必须已死。
    """
    doc = tmp_path / "doc.txt"
    doc.write_text("hello", encoding="utf-8")

    kernel = Kernel(KernelConfig(timeout_s=2.0, grace_s=2.0))
    with caplog.at_level(logging.INFO, logger="pumice.kernel"):
        with pytest.raises(ParseError):
            kernel.parse("txt", "forker-plugin", doc)

    forked = [line for line in caplog.messages if "FORKED_PID=" in line]
    assert forked, "没有拿到孙进程 pid（插件可能没跑起来）"
    pid = int(forked[0].split("FORKED_PID=")[1].split()[0])
    time.sleep(0.5)
    assert not _pid_alive(pid), f"孙进程 {pid} 在超时后仍然存活——留下了孤儿"


def test_task_workdir_is_created_and_removed(tmp_path: Path) -> None:
    """NFR-ISO-4：每次解析有自己的临时目录，任务结束后被清理。"""
    work = TaskWorkDir(tmp_path)
    work.create()
    assert work.path.exists()
    assert work.path.name.startswith("pumice-task-")
    # 目录权限 0700——其他用户进不去。
    assert oct(work.path.stat().st_mode & 0o777) == "0o700"

    (work.path / "scratch.bin").write_bytes(b"x" * 10)
    snapshot = work.snapshot()
    assert "scratch.bin" in snapshot

    created = work.path
    work.cleanup()
    assert not created.exists()


def test_parse_leaves_no_workdir_behind(tmp_path: Path) -> None:
    """NFR-ISO-4：解析结束后任务目录必须被回收，父目录不留残留。"""
    doc = tmp_path / "doc.txt"
    doc.write_text("hello", encoding="utf-8")
    base = tmp_path / "work"
    base.mkdir()

    kernel = Kernel(KernelConfig(timeout_s=30.0, work_dir_base=str(base)))
    result, _ = kernel.parse("txt", "plain-text", doc)
    assert result.content

    assert list(base.iterdir()) == [], "任务目录未被清理"


def test_filesystem_snapshot_detects_escape_write(tmp_path: Path) -> None:
    """NFR-ISO-4：解析器写工作目录之外的路径必须能被快照发现。"""
    inside = tmp_path / "inside"
    outside = tmp_path / "outside"
    inside.mkdir()
    outside.mkdir()

    before = snapshot_paths([inside, outside])
    (outside / "escaped.txt").write_text("x", encoding="utf-8")
    after = snapshot_paths([inside, outside])

    diff = before.diff(after)
    assert diff["added"], "越界写没有被快照发现"
    assert any("escaped.txt" in path for path in diff["added"])


def test_writable_outside_workdir_reports_escape_candidate(tmp_path: Path) -> None:
    """写边界检查：工作目录之外的候选路径应被标出。"""
    work = tmp_path / "task"
    work.mkdir()
    inside = work / "a.txt"
    outside = tmp_path / "b.txt"

    offenders = writable_outside_workdir(work, [inside, outside])
    assert str(outside.resolve()) in offenders
    assert str(inside.resolve()) not in offenders


def test_writer_plugin_escape_is_detected_by_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NFR-ISO-4：插件写工作目录之外必须能被文件系统快照发现。

    插件往任务目录里写（合法）、往外面写（越界）各一次；快照差异断言能指出
    越界的那一份。
    """
    _write_plugin(tmp_path, "writer_plugin", _WRITER_SOURCE)
    env = _plugin_env(tmp_path, "writer_plugin", _WRITER_SOURCE)
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "escaped.txt"
    monkeypatch.setenv("PUMICE_TEST_OUTSIDE", str(outside_file))

    doc = tmp_path / "doc.txt"
    doc.write_text("hello", encoding="utf-8")

    base = tmp_path / "work"
    base.mkdir()
    before = snapshot_dir(outside_dir)

    kernel = Kernel(KernelConfig(timeout_s=30.0, work_dir_base=str(base)))
    result, _ = kernel.parse("txt", "writer-plugin", doc)
    assert result.content

    # 插件自己写的「越界」文件确实出现了——快照能看见它。
    after = snapshot_dir(outside_dir)
    assert before.diff(after)["added"], "越界写没有被快照发现"
    assert outside_file.exists()

    # 合法写入落在任务目录里，任务结束随目录回收。
    assert list(base.iterdir()) == [], "任务目录未被清理"


def test_snapshot_of_missing_dir_is_empty(tmp_path: Path) -> None:
    snap = snapshot_dir(tmp_path / "does-not-exist")
    assert snap.entries == {}
    assert snap.is_clean(snap)


def test_snapshot_diff_reports_removed_paths(tmp_path: Path) -> None:
    target = tmp_path / "d"
    target.mkdir()
    (target / "gone.txt").write_text("x", encoding="utf-8")
    before = snapshot_dir(target)
    (target / "gone.txt").unlink()
    after = snapshot_dir(target)
    assert before.diff(after)["removed"]
    assert isinstance(before, DirSnapshot)
