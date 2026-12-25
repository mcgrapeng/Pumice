"""内核行为测试：往返、超时杀整组、空结果判失败、大结果走落盘。"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from pumice.errors import ParseError
from pumice.kernel.protocol import ParseRequest
from pumice.schema import SCHEMA_VERSION
from pumice.kernel.runner import Kernel, KernelConfig

SLOW_PLUGIN = '''
import subprocess
import sys
import time

from pumice.plugins.registry import PluginSpec, register


def parse(data, ctx):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    with open(ctx.options["pid_file"], "w", encoding="utf-8") as handle:
        handle.write(str(child.pid))
    time.sleep(120)
    return []


register(PluginSpec(name="slow", formats=frozenset({"txt"}), license_id="MIT", handler=parse, egress=()))
'''

EMPTY_PLUGIN = '''
from pumice.plugins.registry import PluginSpec, register


def parse(data, ctx):
    return []


register(PluginSpec(name="empty", formats=frozenset({"txt"}), license_id="MIT", handler=parse, egress=()))
'''

BIG_PLUGIN = '''
from pumice.plugins.base import PageResult
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock


def parse(data, ctx):
    print("plugin stdout noise")
    text = "x" * int(ctx.options.get("size", 1024))
    block = TextBlock(page_number=0, text=text)
    return [PageResult(page_number=0, blocks=(block,), engine_id="big")]


register(PluginSpec(name="big", formats=frozenset({"txt"}), license_id="MIT", handler=parse, egress=()))
'''


def test_kernel_roundtrip(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("第一行\n第二行\n", encoding="utf-8")

    result, events = Kernel().parse("txt", "", source)

    assert result.schema_version == SCHEMA_VERSION
    assert [block.text for block in result.content] == ["第一行", "第二行"]
    assert all(block.page_number == 0 for block in result.content)
    # char_basis 是**基底标识**（schema 2.0.0），不是计量单位——plain-text 的偏移
    # 相对源文件全文，凭据按全文算，`source[start:end]` 能取回块文本。
    assert all(block.char_basis == "source_text" for block in result.content)
    assert all(block.char_unit == "utf16" for block in result.content)
    source_text = "第一行\n第二行\n"
    for block in result.content:
        assert source_text[block.char_start : block.char_end] == block.text
        assert block.char_basis_length == len(source_text.encode("utf-16-le")) // 2
    assert ("plain-text", "ok") in {(e["plugin"], e["outcome"]) for e in events}


def test_kernel_timeout_kills_process_group(tmp_path, plugin_module):
    plugin_module("slowplugin", SLOW_PLUGIN)
    pid_file = tmp_path / "grandchild.pid"
    source = tmp_path / "a.txt"
    source.write_text("x", encoding="utf-8")

    # 超时预算要覆盖工作进程冷启动：机器负载高时 2s 会在插件 fork 之前就掐断
    kernel = Kernel(KernelConfig(timeout_s=10.0, grace_s=1.0))
    with pytest.raises(ParseError) as excinfo:
        kernel.parse("txt", "slow", source, {"pid_file": str(pid_file)})

    assert excinfo.value.code == "timeout"
    grandchild = int(pid_file.read_text(encoding="utf-8").strip())
    assert _wait_gone(grandchild), "插件自己 fork 的子孙进程必须随进程组一起被杀"


def test_kernel_empty_result_is_failure(tmp_path, plugin_module):
    plugin_module("emptyplugin", EMPTY_PLUGIN)
    source = tmp_path / "a.txt"
    source.write_text("x", encoding="utf-8")

    with pytest.raises(ParseError) as excinfo:
        Kernel().parse("txt", "empty", source)

    assert excinfo.value.code == "empty"


def test_kernel_large_result_goes_to_disk(tmp_path, plugin_module):
    plugin_module("bigplugin", BIG_PLUGIN)
    source = tmp_path / "a.txt"
    source.write_text("x", encoding="utf-8")

    kernel = Kernel(KernelConfig(result_inline_max_bytes=1024))
    request = ParseRequest(
        plugin="big",
        file_path=str(source),
        format="txt",
        max_inline_bytes=1024,
        options={"size": 100_000},
    )

    response, stdout = kernel.exchange(request)

    assert response.result is None
    assert response.result_path is not None
    assert Path(response.result_path).stat().st_size > 100_000
    assert len(stdout) < 2048, "大结果不得走管道"
    Path(response.result_path).unlink(missing_ok=True)

    result, _ = kernel.parse("txt", "big", source, {"size": 100_000})
    assert result.content[0].text == "x" * 100_000


def test_kernel_unsupported_format_is_rejected(tmp_path):
    source = tmp_path / "a.bin"
    source.write_bytes(b"\x00\x01")

    with pytest.raises(ParseError) as excinfo:
        Kernel().parse("nope", "", source)

    assert excinfo.value.code == "unsupported"


def _running(pid: int) -> bool:
    """进程是否还活着（僵尸不算活着）。

    用 psutil 直接读内核状态，不起 ``ps`` 子进程 —— 受限环境里 shell
    命令起不来，那会让「断言进程已死」变成「断言命令能跑」。
    """
    import psutil

    try:
        proc = psutil.Process(pid)
    except psutil.Error:
        return False
    try:
        return proc.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def _wait_gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _running(pid):
            return True
        time.sleep(0.1)
    return not _running(pid)
