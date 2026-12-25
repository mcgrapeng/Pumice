"""OCR 插件：Tesseract 识别。

图片直识走 `tesseract`；扫描版 PDF 要先栅格化，栅格化靠 poppler 的 pdftoppm，
所以单列一个 `tesseract-pdf` 插件——加载前检查各自按真实外部依赖探，
`pdftoppm` 不在时 pdf 档如实报不可用，而不是请求进来才炸。

这是降级链的最后一档（ADR-005）。文本层抽不出的页由它补，补了就标
`degraded`。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import basis_fields
from pumice.plugins.registry import PluginSpec, find_binary, register
from pumice.process import CommandTimeout, run
from pumice.schema import TextBlock

OCR_TIMEOUT_S = 120.0
DEFAULT_LANG = "chi_sim+eng"
DEFAULT_DPI = 150

IMAGE_FORMATS = frozenset({"png", "jpg", "gif", "bmp", "tiff", "webp"})


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _lang(ctx: EngineContext) -> str:
    value = ctx.options.get("ocr_lang")
    return str(value) if value else DEFAULT_LANG


def _dpi(ctx: EngineContext) -> int:
    try:
        return int(ctx.options.get("ocr_dpi", DEFAULT_DPI))
    except (TypeError, ValueError):
        return DEFAULT_DPI


def _ocr_image(binary: str, image: Path, lang: str) -> str:
    try:
        proc = run(
            [binary, str(image), "stdout", "-l", lang],
            timeout=OCR_TIMEOUT_S,
        )
    except CommandTimeout as exc:
        raise ParseError("corrupt", "tesseract 超时") from exc
    if proc.returncode != 0:
        raise ParseError("corrupt", "tesseract 无法识别该页")
    return proc.stdout.decode("utf-8", errors="replace")


def _ocr_pdf(data: bytes, ctx: EngineContext, binary: str) -> list[PageResult]:
    pdftoppm = find_binary("pdftoppm")
    if pdftoppm is None:
        raise ParseError("unsupported", "环境里没有 pdftoppm")
    lang = _lang(ctx)
    dpi = _dpi(ctx)
    results: list[PageResult] = []
    with tempfile.TemporaryDirectory(prefix="pumice-ocr-") as tmp:
        source = Path(tmp) / "input.pdf"
        source.write_bytes(data)
        targets = ctx.pages if ctx.pages is not None else None
        if targets is not None and not targets:
            return results
        first = min(targets) + 1 if targets else 1
        last = max(targets) + 1 if targets else None
        cmd = [pdftoppm, "-r", str(dpi), "-png"]
        if targets is not None:
            cmd += ["-f", str(first), "-l", str(last)]
        cmd += [str(source), str(Path(tmp) / "page")]
        try:
            proc = run(cmd, timeout=OCR_TIMEOUT_S)
        except CommandTimeout as exc:
            raise ParseError("corrupt", "pdftoppm 超时") from exc
        if proc.returncode != 0:
            raise ParseError("corrupt", "pdftoppm 无法栅格化该 PDF")
        for image in sorted(Path(tmp).glob("page*.png")):
            index = int(image.stem.split("-")[-1]) - 1
            if targets is not None and index not in targets:
                continue
            text = _ocr_image(binary, image, lang)
            results.append(_page_result(index, text))
    return results


def _page_result(index: int, text: str) -> PageResult:
    blocks: tuple[TextBlock, ...] = ()
    stripped = text.strip()
    if stripped:
        blocks = (
            TextBlock(
                page_number=index,
                page_label=str(index + 1),
                text=stripped,
                char_start=0,
                char_end=_utf16_len(stripped),
                # 基底是**本页识别文本**：偏移每页从 0 重新开始。
                **basis_fields(stripped, "page_text"),
            ),
        )
    return PageResult(page_number=index, blocks=blocks, engine_id="tesseract")


def parse_ocr_image(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """图片直识。"""
    binary = find_binary("tesseract")
    if binary is None:
        raise ParseError("unsupported", "环境里没有 tesseract")
    lang = _lang(ctx)
    with tempfile.TemporaryDirectory(prefix="pumice-ocr-") as tmp:
        image = Path(tmp) / "input.img"
        image.write_bytes(data)
        text = _ocr_image(binary, image, lang)
    return [_page_result(0, text)]


def parse_ocr_pdf(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """扫描版 PDF：先栅格化再识。栅格化靠 poppler 的 pdftoppm。"""
    binary = find_binary("tesseract")
    if binary is None:
        raise ParseError("unsupported", "环境里没有 tesseract")
    return _ocr_pdf(data, ctx, binary)


register(
    PluginSpec(
        name="tesseract",
        formats=IMAGE_FORMATS,
        license_id="Apache-2.0",
        requires_external=("tesseract",),
        handler=parse_ocr_image,
        egress=(),
        install_hint="安装 tesseract-ocr 与 chi_sim 语言包",
        capabilities=frozenset({"ocr"}),
        cost_class="standard",
        page_select="none",
    )
)

register(
    PluginSpec(
        name="tesseract-pdf",
        formats=frozenset({"pdf"}),
        license_id="Apache-2.0",
        requires_external=("tesseract", "pdftoppm"),
        handler=parse_ocr_pdf,
        egress=(),
        install_hint="安装 tesseract-ocr、chi_sim 语言包与 poppler-utils",
        capabilities=frozenset({"ocr"}),
        cost_class="standard",
        page_select="span",
    )
)
