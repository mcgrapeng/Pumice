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
from pumice.headings import (
    SIZE_TOLERANCE,
    infer_heading_levels,
    is_heading_candidate,
)
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import PARSED_BLOCKS_FIELDS, attach_basis, clamp_bbox
from pumice.plugins.pdf_blocks import (
    parse_markdown_blocks,
    squash,
)
from pumice.plugins.pdf_fidelity import document_fidelity
from pumice.plugins.pdf_images import page_images
from pumice.plugins.pdf_labels import document_info, label_for, page_labels
from pumice.plugins.pdf_open import open_pdf
from pumice.plugins.registry import PluginSpec, register
from pumice.plugins.signals import DocumentSignals, PageSignal
from pumice.schema import BBox, ContentBlock, TextBlock

_PAGE_EXTRA_KEY = "engine__pdf_inspector"
_OCR_REASONS_KEY = "engine__pdf_ocr_reasons"
MAX_PAGES = 2000


def _page_count(inspector: Any, data: bytes) -> int:
    """探测页数；分类失败返回 0（交给主提取器给稳定错误）。"""
    try:
        classification = inspector.classify_pdf_bytes(data)
    except ValueError as exc:
        if "encrypted" in str(exc).lower():
            raise ParseError("encrypted", "PDF 已加密，需要口令") from exc
        return 0
    except Exception:  # noqa: BLE001 - 分类失败交给主提取器给稳定错误
        return 0
    return int(getattr(classification, "page_count", 0) or 0)


def _check_page_limit(inspector: Any, data: bytes, truncate: bool = False) -> int | None:
    """NFR-LIM-2：超页数拒收；`truncate=True` 时改为降级为前 MAX_PAGES 页。

    返回被截断前的总页数（截断发生时为 > MAX_PAGES 的整数），未截断返回 None。
    降级路径要 `mark_truncated`（`truncate_reasons`），消费方据此知道结果不完整。
    """
    count = _page_count(inspector, data)
    if count <= MAX_PAGES:
        return None
    if not truncate:
        raise ParseError("too_large", "PDF 页数超出上限")
    return count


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
) -> tuple[bool, dict[int, tuple[float, bool, bool]]]:
    """按块顺序在定位文本流中查找块文本并补 bbox。

    返回 (是否因旋转页跳过, 每个块匹配到的样式)。样式供标题层级推断用。
    """
    if not items or dims is None:
        return False, {}
    if _page_rotated(items):
        return True, {}
    width, height = dims
    chunks: list[str] = []
    boxes: list[BBox | None] = []
    styles: list[tuple[float, bool, bool]] = []
    for item in items:
        text = squash(str(getattr(item, "text", "") or ""))
        if not text:
            continue
        chunks.append(text)
        boxes.append(_item_bbox(item, width, height))
        styles.append(_item_style(item))
    stream = "".join(chunks)
    if not stream:
        return False, {}
    offsets: list[tuple[int, int, BBox | None]] = []
    cursor = 0
    for chunk, box in zip(chunks, boxes, strict=True):
        offsets.append((cursor, cursor + len(chunk), box))
        cursor += len(chunk)
    pointer = 0
    block_styles: dict[int, tuple[float, bool, bool]] = {}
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
        # 记下这个块匹配到的字号/字重，供标题层级推断用。
        block_styles[index] = _merged_style(
            [style for (cs, ce, _), style in zip(offsets, styles, strict=True)
             if ce > start and cs < end]
        )
    return False, block_styles


def _apply_heading_levels(
    results: list[PageResult],
    pending: list[tuple[int, list[ContentBlock], dict[int, tuple[float, bool, bool]]]],
    items_by_page: dict[int, list[Any]],
) -> None:
    """推断标题层级，回填 `heading_level` 与 `content_origin`。

    **层级是文档级的**——同一份文档里「第 3 章」在第 2 页和第 40 页是同
    一级，所以要等所有页都处理完再统一推断。

    **标题候选直接从定位文本流取**，不从块取。原因：上游布局模型会把
    标题与相邻正文**合并成一个 Markdown 段落**（实测：13pt 的
    `Subsection 1.1.1` 被并进正文段落，表现为 `**Subsection 1.1.1**`），
    此时块级信息已经丢了标题的存在。定位文本项是行级的，字号与字重
    都准——这才是可靠来源。

    判定（抄 Docling 的视觉样式阶段）：字号大于正文 + 行短 → 标题候选。
    层级按字号定（字号越大层级越高），编号标记优先。
    """
    all_sizes: list[tuple[float, int]] = [
        (
            float(getattr(item, "font_size", 0.0) or 0.0),
            len(str(getattr(item, "text", "") or "")),
        )
        for items in items_by_page.values()
        for item in items
        if float(getattr(item, "font_size", 0.0) or 0.0) > 0
    ]
    if not all_sizes:
        return
    body_size = _mode_size(all_sizes)

    # 逐页收集标题候选 item
    candidates: list[tuple[int, str, float, bool, bool]] = []
    for page_index, _blocks, _styles in pending:
        for item in items_by_page.get(page_index, []):
            text = squash(str(getattr(item, "text", "") or ""))
            if not text:
                continue
            size = float(getattr(item, "font_size", 0.0) or 0.0)
            if not is_heading_candidate(text, size, body_size):
                continue
            candidates.append(
                (
                    page_index,
                    text,
                    size,
                    bool(getattr(item, "is_bold", False)),
                    bool(getattr(item, "is_italic", False)),
                )
            )

    if not candidates:
        return

    levels = infer_heading_levels(
        [(text, size, bold, italic) for _, text, size, bold, italic in candidates]
    )
    # 按页归组，匹配到块
    by_page: dict[int, list[ContentBlock]] = {
        page_index: blocks for page_index, blocks, _ in pending
    }
    changed: dict[int, list[ContentBlock]] = {}
    # 页级标题清单：块级装不下时（标题与正文合并成一个块），这里仍能查到。
    page_headings: dict[int, list[dict[str, object]]] = {}
    for position, (page_index, text, size, _bold, _italic) in enumerate(candidates):
        level = levels.get(position)
        if level is None:
            continue
        page_headings.setdefault(page_index, []).append(
            {"text": text, "level": level, "fontSize": round(size, 2)}
        )
        blocks = by_page[page_index]
        target = squash(text)
        for block_index, block in enumerate(blocks):
            if getattr(block, "type", "") != "text":
                continue
            block_text = squash(_block_text(block))
            if block_text != target:
                # 块里还混着别的内容——上游把标题与正文并进了一个块。
                # 标整块为 title 会让「过滤导航区」的逻辑误判，把正文也滤掉。
                continue
            # items 的判定更可靠（行级、字号准），覆盖 Markdown 的 `#` 数量
            blocks[block_index] = block.model_copy(
                update={"heading_level": level, "content_origin": "title"}
            )
            changed[page_index] = blocks
            break
    for page_index, blocks in changed.items():
        results[page_index] = replace(results[page_index], blocks=tuple(blocks))
    if page_headings:
        # 挂到第 0 页的 extra——路由会把页级 extra 合并到文档级。
        payload = {
            str(page): headings for page, headings in sorted(page_headings.items())
        }
        results[0] = replace(
            results[0],
            extra={**results[0].extra, "pumice__pdf__headings": payload},
        )


def _mode_size(sizes: list[tuple[float, int]]) -> float:
    """正文字号：按**字符量**加权后占比最高的字号。

    不能按项数取众数——文档里标题多正文少时（或每个字号只出现一次时）
    众数会退化成任意选取，正文反而被当成小字。按字符量加权：正文段落
    字符多，标题字符少，加权后正文字号自然占多数。
    """
    if not sizes:
        return 0.0
    weights: dict[int, float] = {}
    totals: dict[int, list[float]] = {}
    for size, chars in sizes:
        key = round(size / SIZE_TOLERANCE) if size > 0 else 0
        weights[key] = weights.get(key, 0.0) + max(1, chars)
        totals.setdefault(key, []).append(size)
    best_key = max(weights, key=lambda key: weights[key])
    members = totals[best_key]
    return sum(members) / len(members)


def _item_style(item: Any) -> tuple[float, bool, bool]:
    """取定位文本项的字号与字重。"""
    try:
        size = float(getattr(item, "font_size", 0.0) or 0.0)
    except (TypeError, ValueError):
        size = 0.0
    return (size, bool(getattr(item, "is_bold", False)), bool(getattr(item, "is_italic", False)))


def _merged_style(styles: list[tuple[float, bool, bool]]) -> tuple[float, bool, bool]:
    """合并多个文本项的样式：取中位字号，字重取「有粗体就有」。

    取中位而不是最大——标题行里偶尔混进的降数字号（脚注引用）不该拉低
    标题的层级。
    """
    if not styles:
        return (0.0, False, False)
    sizes = sorted(s for s, _, _ in styles if s > 0)
    size = sizes[len(sizes) // 2] if sizes else 0.0
    bold = any(b for _, b, _ in styles)
    italic = all(i for _, _, i in styles) if styles else False
    return (size, bold, italic)


def _line_blocks_from_items(
    items: list[Any], page_number: int, page_label: str | None = None
) -> tuple[TextBlock, ...]:
    """升档页的最佳努力文本：按基线归并定位文本。"""
    if not items:
        return ()
    label = page_label or str(page_number + 1)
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
    span_texts: list[str] = []
    offset = 0
    for line in lines:
        line.sort(key=lambda it: float(it.x))
        text = " ".join(str(it.text).strip() for it in line if str(it.text).strip())
        if not text:
            continue
        span_texts.append(text)
        blocks.append(
            TextBlock(
                page_number=page_number,
                page_label=label,
                text=text,
                char_start=offset,
                char_end=offset + _utf16_len(text),
                **PARSED_BLOCKS_FIELDS,
            )
        )
        offset += _utf16_len(text) + 1
    return attach_basis(blocks, span_texts)


def _markdown_fallback(
    markdown: str, page_number: int, page_label: str | None = None
) -> tuple[TextBlock, ...]:
    blocks = parse_markdown_blocks(markdown, page_number, page_label)
    return tuple(block for block in blocks if isinstance(block, TextBlock))


def _ocr_reason_meta(extraction: Any) -> dict[str, str]:
    """pdf-inspector 逐页 OCR 原因：兼容 0/1 基与字段缺失。"""
    reasons: dict[str, str] = {}
    raw = getattr(extraction, "ocr_reasons_by_page", None) or []
    for entry in raw:
        reasons[str(entry.page)] = ",".join(str(r) for r in (entry.reasons or []))
    return reasons


def _detect_encrypted(data: bytes) -> bool:
    """探测 PDF 是否加密（不消费外部资源）。

    pdf-inspector 的 ``classify_pdf_bytes`` 把加密 PDF 判成 ``scanned``，
    于是降级链会走向 OCR——为一个解不开的文件白付 OCR 的代价。NFR-SEC-6
    要求加密文档「在消耗任何外部资源前拒收」，所以这里自己先探一次。

    判据是 trailer 里的 ``/Encrypt`` 引用。加密信息在文件尾，但 PDF 允许
    尾部有少量填充垃圾，所以从文件尾往前扫 4 KB。

    **仅权限加密（空密码可开）不在这里拒收**——交给 `pdf_open.open_pdf`
    区分后重写成未加密副本再走链路（与 file-parser-api 的同一结论）。
    """
    return _has_encrypt_marker(data)


def _has_encrypt_marker(data: bytes) -> bool:
    tail = data[-4096:] if len(data) > 4096 else data
    return b"/Encrypt" in tail


def parse_pdf_inspector(data: bytes, ctx: EngineContext) -> list[PageResult]:
    import pdf_inspector as inspector

    data, permission_rewritten = open_pdf(data)

    extract_markdown = getattr(inspector, "extract_pages_markdown_bytes")
    extract_positions = getattr(inspector, "extract_text_with_positions_bytes")

    targets = ctx.pages
    if targets is not None and not targets:
        return []
    truncate_pages = bool((ctx.options or {}).get("truncatePages"))
    truncated_from = _check_page_limit(inspector, data, truncate=truncate_pages)
    if truncated_from is not None:
        # NFR-LIM-2 的降级路径：只取前 MAX_PAGES 页，并在第 0 页挂截断原因。
        targets = tuple(range(MAX_PAGES)) if targets is None else tuple(
            page for page in targets if page < MAX_PAGES
        )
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
    # M2：文档自带的页标签（/PageLabels）。读不到就回落 `str(page + 1)`——既有口径。
    labels = page_labels(data)
    # M3：/Info 与 XMP 两套元数据，落 extra（不进核心 schema）。
    pdf_info = document_info(data)
    # M1：8 类业务保真（outline / 批注 / AcroForm / 附件 / 签名 / JS / 线性化 / Tagged）。
    pdf_fidelity = document_fidelity(data, target_pages)
    # 图片：每页的嵌入图（图表/插图）产 ImageBlock（research/16 记的缺口）。
    # 只带 image_id 哈希与 bbox，不出口字节（NFR-SEC-8）。
    images_by_page = page_images(data, set(target_pages) if targets is not None else None)

    results: list[PageResult] = []
    ocr_reasons = _ocr_reason_meta(extraction)
    # 待推断标题层级的页：(results 下标, 块列表, 块样式)
    pending: list[tuple[int, list[ContentBlock], dict[int, tuple[float, bool, bool]]]] = []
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
            label = label_for(labels, number)
            fallback = _line_blocks_from_items(items, number, label)
            if not fallback:
                fallback = _markdown_fallback(markdown, number, label)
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

        blocks: list[ContentBlock] = list(
            parse_markdown_blocks(markdown, number, label_for(labels, number))
        )
        skipped, block_styles = _assign_bboxes(blocks, items, dims_by_page.get(number))
        if skipped:
            warnings.append(f"bbox_skipped_rotated:{number}")
        # 图片块排在本页文本块之后——文本是主路径，图是补充锚点；
        # bbox 已经带在 ImageBlock 上（左上原点口径与文本一致）。
        blocks.extend(images_by_page.get(number, ()))
        pending.append((len(results), blocks, block_styles))
        results.append(
            PageResult(
                page_number=number,
                blocks=tuple(blocks),
                engine_id="pdf-inspector",
                warnings=tuple(warnings),
            )
        )

    _apply_heading_levels(results, pending, items_by_page)

    meta = {
        "pages": extraction.pages_with_tables,
        "pages_with_columns": extraction.pages_with_columns,
        "is_complex": bool(extraction.is_complex),
        "permission_encrypted": permission_rewritten,
    }
    extra: dict[str, Any] = {_PAGE_EXTRA_KEY: meta}
    if pdf_info:
        # M3：`/Info` 与 XMP 两套元数据**不合并**（同名字段可以不一致，以哪套
        # 为准是消费方的产品决定）。落 extra 不进核心 schema——文档属性是开放
        # 集合，塞进 ParsedFile 会让契约跟着每个 PDF 工具的字段表漂。
        extra["engine__pdf_info"] = pdf_info
    if pdf_fidelity:
        # M1：落 extra 不进核心 schema——保真信息是文档属性，不是 RAG 检索单元；
        # 批注与表单字段进 content[] 会被当成正文切 chunk。
        extra["engine__pdf_fidelity"] = pdf_fidelity
    if ocr_reasons:
        extra[_OCR_REASONS_KEY] = ocr_reasons
    if results:
        # 合并而不是覆盖——标题清单在 _apply_heading_levels 里已挂进第 0 页。
        merged = {**results[0].extra, **extra}
        if truncated_from is not None:
            warnings_note = f"pdf_pages_truncated:{MAX_PAGES}/{truncated_from}"
            results[0] = replace(
                results[0],
                extra=merged,
                warnings=results[0].warnings + (warnings_note,),
                truncate_reasons=results[0].truncate_reasons
                + (f"pdf_pages_truncated:{MAX_PAGES}",),
            )
        else:
            results[0] = replace(results[0], extra=merged)
    return results


def probe_pdf_inspector(data: bytes, ctx: EngineContext) -> DocumentSignals | None:  # noqa: ARG001
    """轻量分类探针（ADR-017）：只调 `classify_pdf_bytes`，不抽全文。

    映射：`pdf_type` → 归因原因，`pages_needing_ocr`（**0 基**）→
    `needs_ocr`，`confidence` 透传。`classify_pdf_bytes` 给不出表格/分栏
    信息（那些要 `extract_pages_markdown_bytes`，即主解析），也不区分
    空白页与扫描页——这里不猜：`blank` / `has_table` / `has_columns` 保持
    默认 False，对应规则等更强的探针落地再启用。

    失败（加密、损坏、缺依赖）一律返回 None：预路由退回档位顺序，不把
    分类失败变成解析失败。
    """
    import pdf_inspector as inspector

    try:
        classification = inspector.classify_pdf_bytes(data)
    except Exception:  # noqa: BLE001 - 分类失败不阻塞主路径
        return None
    try:
        page_count = int(getattr(classification, "page_count", 0) or 0)
    except (TypeError, ValueError):
        return None
    if page_count <= 0:
        return None
    # 防御超大页数：信号只覆盖前 MAX_PAGES 页（与 pdf-inspector 主路径上限一致）。
    limit = min(page_count, MAX_PAGES)
    pdf_type = str(getattr(classification, "pdf_type", "") or "")
    try:
        confidence = float(getattr(classification, "confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    ocr_pages: set[int] = set()
    for value in getattr(classification, "pages_needing_ocr", ()) or ():
        try:
            page = int(value)
        except (TypeError, ValueError):
            continue
        if 0 <= page < limit:
            ocr_pages.add(page)
    reason = f"pdf_type:{pdf_type}" if pdf_type else ""
    signals = tuple(
        PageSignal(
            page=page,
            needs_ocr=page in ocr_pages,
            reasons=(reason,) if reason else (),
            confidence=confidence,
        )
        for page in range(limit)
    )
    return DocumentSignals(
        pages=signals,
        page_count=page_count,
        source="pdf-inspector:classify",
    )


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
        capabilities=frozenset(
            {
                "text_layer",
                "layout",
                "table_structure",
                "reading_order",
                "bbox",
                "image_region",
            }
        ),
        cost_class="fast",
        page_select="exact",
        probe=probe_pdf_inspector,
    )
)
