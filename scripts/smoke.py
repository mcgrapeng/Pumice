"""容器内冒烟：解析、引擎池与准入门禁在镜像里是否真的生效。

用法：
- smoke.py parse    解析一个文本文件，断言内容非空
- smoke.py pool     打印准入后的引擎池，并断言默认栈不含 GPL 系组件
- smoke.py ocr-fail 模型缺失时必须快速失败，不许悄悄去下载
"""

from __future__ import annotations

import json
import os
import struct
import sys
import time
import zlib
from pathlib import Path

from pumice.admission import ENV_EXCEPTION_PLUGINS
from pumice.kernel.runner import Kernel
from pumice.plugins.registry import PLUGINS, REJECTED, load_modules

TEXT = "Pumice 离线冒烟\n第二行\n"


def _png() -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        + chunk(b"IEND", b"")
    )


def parse() -> int:
    source = Path("/tmp/smoke.txt")
    source.write_text(TEXT, encoding="utf-8")
    result, _ = Kernel().parse("txt", "", source)
    text = "\n".join(block.text for block in result.content)
    assert "离线冒烟" in text, f"解析结果不对：{text!r}"
    print(json.dumps({"ok": True, "chars": len(text)}, ensure_ascii=False))
    return 0


def pool() -> int:
    load_modules()
    admitted = sorted(PLUGINS)
    rejected = sorted(REJECTED)
    print(
        json.dumps(
            {"admitted": admitted, "rejected": rejected}, ensure_ascii=False
        )
    )
    assert "pdf-text" in admitted, "permissive 组件应当进栈"
    named = {
        part.strip()
        for part in os.environ.get(ENV_EXCEPTION_PLUGINS, "").split(",")
        if part.strip()
    }
    for name in ("pdftotext", "soffice-pdf"):
        if name in named:
            assert name in admitted, f"点名的例外组件 {name} 应当进栈"
        else:
            assert name not in admitted, f"{name} 不该在默认栈里"
    return 0


def ocr_fail() -> int:
    source = Path("/tmp/smoke.png")
    source.write_bytes(_png())
    started = time.monotonic()
    try:
        Kernel().parse("png", "", source)
    except Exception as exc:  # noqa: BLE001 - 冒烟脚本要报告任何失败，不挑异常类型
        elapsed = time.monotonic() - started
        print(
            json.dumps(
                {"failed": True, "seconds": round(elapsed, 2), "error": str(exc)},
                ensure_ascii=False,
            )
        )
        return 0
    print(json.dumps({"failed": False}, ensure_ascii=False))
    return 1


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else "parse"
    if command == "parse":
        return parse()
    if command == "pool":
        return pool()
    if command == "ocr-fail":
        return ocr_fail()
    print(f"未知子命令 {command!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
