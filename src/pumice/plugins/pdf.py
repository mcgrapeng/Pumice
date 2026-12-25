"""PDF 文本层插件：pypdf 与 poppler 两个实现，同档互备。"""

from __future__ import annotations

import tempfile
from io import BytesIO
from pathlib import Path

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.registry import PluginSpec, find_binary, register
from pumice.process import CommandTimeout, run
from pumice.schema import TextBlock

PDF_TIMEOUT_S = 60.0


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _page_block(index: int, text: str) -> TextBlock | None:
    if not text.strip():
        return None
    return TextBlock(
        page_number=index,
        page_label=str(index + 1),
        text=text,
        char_start=0,
        char_end=_utf16_len(text),
        char_basis="utf16",
    )


def parse_pdf_text(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """pypdf 直读文本层。抽不出文字的页返回空块，交给路由升档。"""
    from pypdf import PdfReader

    try:
        reader = PdfReader(BytesIO(data))
    except Exception as exc:
        raise ParseError("corrupt", "PDF 结构无法解析") from exc
    if reader.is_encrypted and not reader.decrypt(""):
        raise ParseError("encrypted", "PDF 已加密，需要口令")

    try:
        total = len(reader.pages)
    except Exception as exc:
        raise ParseError("corrupt", "PDF 页结构无法解析") from exc

    targets = ctx.pages if ctx.pages is not None else tuple(range(total))
    results: list[PageResult] = []
    for index in targets:
        if index >= total:
            continue
        try:
            text = reader.pages[index].extract_text() or ""
        except Exception:  # noqa: BLE001 - 单页失败不该拖垮整份文档，抽不出文字的页交给路由升档
            text = ""
        block = _page_block(index, text)
        results.append(
            PageResult(
                page_number=index,
                blocks=(block,) if block else (),
                engine_id="pdf-text",
            )
        )
    return results


def parse_pdftotext(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """poppler 抽文本层。整篇抽一次，按 \f 切页。"""
    binary = find_binary("pdftotext")
    if binary is None:
        raise ParseError("unsupported", "环境里没有 pdftotext")
    with tempfile.TemporaryDirectory(prefix="pumice-pdftotext-") as tmp:
        source = Path(tmp) / "input.pdf"
        source.write_bytes(data)
        try:
            proc = run(
                [binary, "-enc", "UTF-8", str(source), "-"],
                timeout=PDF_TIMEOUT_S,
            )
        except CommandTimeout as exc:
            raise ParseError("corrupt", "pdftotext 超时") from exc
    if proc.returncode != 0:
        raise ParseError("corrupt", "pdftotext 无法解析该 PDF")
    pages = proc.stdout.decode("utf-8", errors="replace").split("\f")
    while pages and not pages[-1].strip():
        pages.pop()

    targets = ctx.pages if ctx.pages is not None else tuple(range(len(pages)))
    results: list[PageResult] = []
    for index in targets:
        if index >= len(pages):
            continue
        block = _page_block(index, pages[index])
        results.append(
            PageResult(
                page_number=index,
                blocks=(block,) if block else (),
                engine_id="pdftotext",
            )
        )
    return results


register(
    PluginSpec(
        name="pdf-text",
        formats=frozenset({"pdf"}),
        license_id="BSD-3-Clause",
        dependencies=("pypdf",),
        handler=parse_pdf_text,
        egress=(),
        install_hint="pip install pypdf",
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
        page_select="exact",
    )
)

register(
    PluginSpec(
        name="pdftotext",
        formats=frozenset({"pdf"}),
        license_id="GPL-2.0-only",
        requires_external=("pdftotext",),
        handler=parse_pdftotext,
        egress=(),
        exception=True,
        install_hint="安装 poppler-utils（提供 pdftotext）",
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
        page_select="exact",
    )
)
