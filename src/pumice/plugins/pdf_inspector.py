"""PDF 快路径插件：pdf-inspector（MIT，零 Python 依赖）。

职责边界：
- 用 `extract_pages_markdown_bytes` 取逐页 Markdown、页面难度与 OCR 路由信号；
- 用 `extract_text_with_positions_bytes` 取定位文本补 `BBox`；
- 不调用 `process_pdf_with_ocr`（需要外部 PDFium/ONNX Runtime/模型权重，
  可选 OCR 仍走现有 `tesseract-pdf` 档）。
"""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.office_common import clamp_bbox
from pumice.plugins.pdf_blocks import (
    parse_markdown_blocks,
    squash,
)
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import BBox, ContentBlock, TextBlock

_PAGE_EXTRA_KEY = "engine__pdf_inspector"
_OCR_REASONS_KEY = "engine__pdf_ocr_reasons"
MAX_PAGES = 2000


def _check_page_limit(inspector: Any, data: bytes) -> None:
    """NFR-LIM-2：进入提取前拒绝超页数文档，避免把整份超大 PDF 拉进内存。"""
    try:
        classification = inspector.classify_pdf_bytes(data)
    except ValueError as exc:
        if "encrypted" in str(exc).lower():
            raise ParseError("encrypted", "PDF 已加密，需要口令") from exc
        return
    except Exception:  # noqa: BLE001 - 分类失败交给主提取器给稳定错误
        return
    count = int(getattr(classification, "page_count", 0) or 0)
    if count > MAX_PAGES:
        raise ParseError("too_large", "PDF 页数超出上限")


def _block_text(block: ContentBlock) -> str:
    if isinstance(block, TextBlock):
        return block.text
    if getattr(block, "type", "") == "table":
        from pumice.plugins.pdf_blocks import blocks_text

        return blocks_text(block)
    return ""


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _page_dimensions(data: bytes, pages: tuple[int, ...]) -> dict[int, tuple[float, float]]:
    """从 pypdf 读每页可见页框（CropBox ∩ MediaBox）的宽高。失败返回空。"""
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data), strict=False)
    except Exception:  # noqa: BLE001 - 定位坐标是增量能力，失败不阻断文本主路径
        return {}
    result: dict[int, tuple[float, float]] = {}
    for index in pages:
        try:
            page = reader.pages[index]
            media = page.mediabox
            crop = page.cropbox
            left = max(float(crop.left), float(media.left))
            right = min(float(crop.right), float(media.right))
            bottom = max(float(crop.bottom), float(media.bottom))
            top = min(float(crop.top), float(media.top))
            if right <= left or top <= bottom:
                left, right = float(media.left), float(media.right)
                bottom, top = float(media.bottom), float(media.top)
            width, height = right - left, top - bottom
            if width > 0 and height > 0:
                result[index] = (width, height)
        except Exception:  # noqa: BLE001 - 单页读不到尺寸就跳过 bbox
            continue
    return result


def _item_bbox(
    item: Any, width: float, height: float
) -> BBox | None:
    x0 = float(item.x) / width
    x1 = (float(item.x) + float(item.width)) / width
    # y 向上、基线在下；转左上原点
    y0 = 1.0 - (float(item.y) + float(item.height)) / height
    y1 = 1.0 - float(item.y) / height
    return clamp_bbox(x0, y0, x1, y1)


def _page_rotated(items: list[Any]) -> bool:
    if not items:
        return False
    rotated = 0
    for item in items:
        rotation = abs(float(getattr(item, "rotation", 0.0))) % 360.0
        if min(rotation, 360.0 - rotation) > 1.0:
            rotated += 1
    return rotated * 2 > len(items)


def _assign_bboxes(
    blocks: list[ContentBlock],
    items: list[Any],
    dims: tuple[float, float] | None,
) -> bool:
    """按块顺序在定位文本流中查找块文本并补 bbox。返回是否因旋转页跳过。"""
    if not items or dims is None:
        return False
    if _page_rotated(items):
        return True
    width, height = dims
    chunks: list[str] = []
    boxes: list[BBox | None] = []
    for item in items:
        text = squash(str(getattr(item, "text", "") or ""))
        if not text:
            continue
        chunks.append(text)
        boxes.append(_item_bbox(item, width, height))
    stream = "".join(chunks)
    if not stream:
        return False
    offsets: list[tuple[int, int, BBox | None]] = []
    cursor = 0
    for chunk, box in zip(chunks, boxes, strict=True):
        offsets.append((cursor, cursor + len(chunk), box))
        cursor += len(chunk)
    pointer = 0
    for index, block in enumerate(blocks):
        target = squash(_block_text(block))
        if not target:
            continue
        start = stream.find(target, pointer)
        if start < 0:
            continue
        end = start + len(target)
        pointer = end
        matched = [
            box
            for chunk_start, chunk_end, box in offsets
            if box is not None and chunk_end > start and chunk_start < end
        ]
        if not matched:
            continue
        union = BBox(
            x0=min(box.x0 for box in matched),
            y0=min(box.y0 for box in matched),
            x1=max(box.x1 for box in matched),
            y1=max(box.y1 for box in matched),
        )
        blocks[index] = block.model_copy(update={"bbox": union})
    return False


def _line_blocks_from_items(items: list[Any], page_number: int) -> tuple[TextBlock, ...]:
    """升档页的最佳努力文本：按基线归并定位文本。"""
    if not items:
        return ()
    ordered = sorted(items, key=lambda it: (-float(it.y), float(it.x)))
    lines: list[list[Any]] = []
    for item in ordered:
        text = str(getattr(item, "text", "") or "")
        if not text.strip():
            continue
        tolerance = max(1.0, float(getattr(item, "height", 10.0)) * 0.5)
        if lines and abs(float(lines[-1][0].y) - float(item.y)) <= tolerance:
            lines[-1].append(item)
        else:
            lines.append([item])
    blocks: list[TextBlock] = []
    offset = 0
    for line in lines:
        line.sort(key=lambda it: float(it.x))
        text = " ".join(str(it.text).strip() for it in line if str(it.text).strip())
        if not text:
            continue
        blocks.append(
            TextBlock(
                page_number=page_number,
                page_label=str(page_number + 1),
                text=text,
                char_start=offset,
                char_end=offset + _utf16_len(text),
                char_basis="utf16",
            )
        )
        offset += _utf16_len(text) + 1
    return tuple(blocks)


def _markdown_fallback(markdown: str, page_number: int) -> tuple[TextBlock, ...]:
    blocks = parse_markdown_blocks(markdown, page_number)
    return tuple(block for block in blocks if isinstance(block, TextBlock))


def _ocr_reason_meta(extraction: Any) -> dict[str, str]:
    """pdf-inspector 逐页 OCR 原因：兼容 0/1 基与字段缺失。"""
    reasons: dict[str, str] = {}
    raw = getattr(extraction, "ocr_reasons_by_page", None) or []
    for entry in raw:
        reasons[str(entry.page)] = ",".join(str(r) for r in (entry.reasons or []))
    return reasons


def parse_pdf_inspector(data: bytes, ctx: EngineContext) -> list[PageResult]:
    import pdf_inspector as inspector

    extract_markdown = getattr(inspector, "extract_pages_markdown_bytes")
    extract_positions = getattr(inspector, "extract_text_with_positions_bytes")

    targets = ctx.pages
    if targets is not None and not targets:
        return []
    _check_page_limit(inspector, data)
    page_list = list(targets) if targets is not None else None
    try:
        extraction = extract_markdown(data, pages=page_list)
    except ValueError as exc:
        message = str(exc).lower()
        if "encrypted" in message:
            raise ParseError("encrypted", "PDF 已加密，需要口令") from exc
        raise ParseError("corrupt", "PDF 结构无法解析") from exc
    except Exception as exc:  # noqa: BLE001 - 引擎异常收敛成稳定错误码
        raise ParseError("corrupt", "PDF 结构无法解析") from exc

    target_pages = tuple(
        sorted(
            page.page
            for page in extraction.pages
            if targets is None or page.page in targets
        )
    )
    try:
        # pdf-inspector 的定位文本接口按 1 基页号过滤（extract_pages_markdown 则是 0 基）
        positioned = extract_positions(
            data,
            pages=[page + 1 for page in target_pages] if targets is not None else None,
        )
    except Exception:  # noqa: BLE001 - 定位文本失败不影响 Markdown 主路径
        positioned = []
    items_by_page: dict[int, list[Any]] = {}
    for item in positioned:
        items_by_page.setdefault(int(item.page) - 1, []).append(item)
    dims_by_page = _page_dimensions(data, target_pages)

    results: list[PageResult] = []
    ocr_reasons = _ocr_reason_meta(extraction)
    for page in extraction.pages:
        number = int(page.page)
        if targets is not None and number not in targets:
            continue
        items = items_by_page.get(number, [])
        markdown = str(page.markdown or "")
        reason = getattr(page, "ocr_reason", None)
        warnings: list[str] = []
        if reason:
            warnings.append(f"pdf_ocr_reason:{reason}")
        needs_ocr = bool(getattr(page, "needs_ocr", False))
        if needs_ocr or not markdown.strip():
            fallback = _line_blocks_from_items(items, number)
            if not fallback:
                fallback = _markdown_fallback(markdown, number)
            results.append(
                PageResult(
                    page_number=number,
                    blocks=(),
                    engine_id="pdf-inspector",
                    escalate=needs_ocr or not markdown.strip(),
                    fallback_blocks=fallback,
                    warnings=tuple(warnings),
                )
            )
            continue

        blocks: list[ContentBlock] = list(parse_markdown_blocks(markdown, number))
        skipped = _assign_bboxes(blocks, items, dims_by_page.get(number))
        if skipped:
            warnings.append(f"bbox_skipped_rotated:{number}")
        results.append(
            PageResult(
                page_number=number,
                blocks=tuple(blocks),
                engine_id="pdf-inspector",
                warnings=tuple(warnings),
            )
        )

    meta = {
        "pages": extraction.pages_with_tables,
        "pages_with_columns": extraction.pages_with_columns,
        "is_complex": bool(extraction.is_complex),
    }
    extra: dict[str, Any] = {_PAGE_EXTRA_KEY: meta}
    if ocr_reasons:
        extra[_OCR_REASONS_KEY] = ocr_reasons
    if results:
        results[0] = replace(results[0], extra=extra)
    return results


register(
    PluginSpec(
        name="pdf-inspector",
        formats=frozenset({"pdf"}),
        license_id="MIT",
        dependencies=("pdf_inspector",),
        handler=parse_pdf_inspector,
        egress=(),
        install_hint="pip install pdf-inspector",
        resource_limits={"max_pages": MAX_PAGES},
    )
)
