"""LibreOffice 转 PDF：老 Office 格式与 ODF 的兜底渲染路径。

只在降级链里被调用，产出 PDF 后交给文本层／OCR 档（ADR-002 Office 约束：
渲染识别只作显式降级）。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext
from pumice.plugins.registry import PluginSpec, find_binary, register
from pumice.process import CommandTimeout, run

SOFFICE_TIMEOUT_S = 120.0

CONVERTIBLE = frozenset(
    {"doc", "rtf", "odt", "ods", "odp", "epub", "docx", "pptx", "xlsx", "xls", "ppt"}
)


def convert_to_pdf(data: bytes, ctx: EngineContext) -> bytes:
    binary = find_binary("soffice")
    if binary is None:
        raise ParseError("unsupported", "环境里没有 soffice")
    with tempfile.TemporaryDirectory(prefix="pumice-soffice-") as tmp:
        root = Path(tmp).resolve()
        source = root / f"input.{ctx.format}"
        source.write_bytes(data)
        cmd = [
            binary,
            f"-env:UserInstallation=file://{root / 'profile'}",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(root),
            str(source),
        ]
        try:
            proc = run(cmd, timeout=SOFFICE_TIMEOUT_S)
        except CommandTimeout as exc:
            raise ParseError("corrupt", "soffice 转换超时") from exc
        output = root / "input.pdf"
        if proc.returncode != 0 or not output.exists():
            raise ParseError("corrupt", "soffice 无法转换该文档")
        return output.read_bytes()


register(
    PluginSpec(
        name="soffice-pdf",
        formats=CONVERTIBLE,
        license_id="MPL-2.0",
        converter=convert_to_pdf,
        output_format="pdf",
        requires_external=("soffice",),
        egress=(),
        exception=True,
        install_hint="安装 LibreOffice（提供 soffice）",
        capabilities=frozenset(),
        cost_class="standard",
        page_select="none",
    )
)
