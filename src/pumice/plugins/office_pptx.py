"""PPTX 结构直读插件（OOXML，主路径）。

处理组坐标变换、形状阅读顺序、合并单元格、speaker notes、comments、
hidden slide、chart 数据与图片块；不改 Core Schema 字段面，结构信息放
`pumice__blocks` 扩展命名空间。
"""

from __future__ import annotations

import hashlib
import re
from io import BytesIO
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import (
    PARSED_BLOCKS_FIELDS,
    attach_basis,
    clamp_bbox,
    docprops,
    open_zip_safely,
    parse_xml_bytes,
    precheck_xml_parts,
    sanitize_url,
    table_html,
    utf16_len,
)
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import BBox, ContentBlock, ImageBlock, TableBlock, TextBlock

_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_NS = {"p": _P, "a": _A, "r": _R, "c": _C}
_MAX_SLIDES = 10_000
_MAX_BLOCKS = 100_000
_MAX_CHART_POINTS = 50_000


def _q(tag: str) -> str:
    prefix, local = tag.split(":", 1)
    return f"{{{_NS[prefix]}}}{local}"


def _image_id(blob: bytes) -> str:
    return f"sha256:{hashlib.sha256(blob).hexdigest()[:16]}"


def _group_transform(xfrm: Any) -> tuple[float, float, float, float]:
    """组自身坐标 → 父坐标的线性映射 (sx, sy, tx, ty)。"""
    def attr(node: Any, name: str, default: float) -> float:
        if node is None:
            return default
        try:
            return float(node.get(name, default))
        except (TypeError, ValueError):
            return default

    if xfrm is None:
        return 1.0, 1.0, 0.0, 0.0
    off = xfrm.find(_q("a:off"))
    ext = xfrm.find(_q("a:ext"))
    ch_off = xfrm.find(_q("a:chOff"))
    ch_ext = xfrm.find(_q("a:chExt"))
    ox = attr(off, "x", 0.0)
    oy = attr(off, "y", 0.0)
    ex = attr(ext, "cx", 0.0)
    ey = attr(ext, "cy", 0.0)
    cx = attr(ch_off, "x", ox)
    cy = attr(ch_off, "y", oy)
    cex = attr(ch_ext, "cx", ex)
    cey = attr(ch_ext, "cy", ey)
    sx = (ex / cex) if cex else 1.0
    sy = (ey / cey) if cey else 1.0
    return sx, sy, ox - cx * sx, oy - cy * sy


def _compose_affine(
    outer: tuple[float, float, float, float],
    inner: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    osx, osy, otx, oty = outer
    isx, isy, itx, ity = inner
    return osx * isx, osy * isy, osx * itx + otx, osy * ity + oty


def _apply_affine(
    bounds: tuple[float, float, float, float],
    affine: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    sx, sy, tx, ty = affine
    left, top, width, height = bounds
    return left * sx + tx, top * sy + ty, width * sx, height * sy


def _bbox(
    left: float,
    top: float,
    width: float,
    height: float,
    slide_w: float,
    slide_h: float,
) -> BBox | None:
    if slide_w <= 0 or slide_h <= 0:
        return None
    return clamp_bbox(left / slide_w, top / slide_h, (left + width) / slide_w, (top + height) / slide_h)


def _shape_bounds(shape: Any) -> tuple[float, float, float, float]:
    left = float(getattr(shape, "left", 0) or 0)
    top = float(getattr(shape, "top", 0) or 0)
    width = float(getattr(shape, "width", 0) or 0)
    height = float(getattr(shape, "height", 0) or 0)
    return left, top, width, height


def _flatten_shapes(
    shapes: Any,
    affine: tuple[float, float, float, float] = (1.0, 1.0, 0.0, 0.0),
) -> list[tuple[Any, tuple[float, float, float, float]]]:
    """递归展开组形状，并把所有子形状坐标合成到 slide 坐标（EMU）。"""
    items: list[tuple[Any, tuple[float, float, float, float]]] = []
    for shape in shapes:
        bounds = _apply_affine(_shape_bounds(shape), affine)
        shape_type = getattr(shape, "shape_type", None)
        if shape_type is not None and int(shape_type) == 6:  # MSO_SHAPE_TYPE.GROUP
            try:
                grp_pr = shape._element.find(_q("p:grpSpPr"))
                xfrm = grp_pr.find(_q("a:xfrm")) if grp_pr is not None else None
                local = _group_transform(xfrm)
            except Exception:  # noqa: BLE001 - 变换解析失败按恒等处理
                local = (1.0, 1.0, 0.0, 0.0)
            child_affine = _compose_affine(affine, local)
            items.extend(_flatten_shapes(shape.shapes, child_affine))
            continue
        items.append((shape, bounds))
    return items


def _table_block(table: Any, page: int, page_label: str) -> TableBlock | None:
    rows_data = list(table.rows)
    cols = len(table.columns)
    if not rows_data or cols == 0:
        return None
    rows: list[list[str]] = []
    spans: dict[tuple[int, int], tuple[int, int]] = {}
    for r_index, row in enumerate(rows_data):
        cells = []
        for c_index, cell in enumerate(row.cells):
            if getattr(cell, "is_spanned", False):
                cells.append("")
                continue
            text = cell.text.strip()
            cells.append(text)
            if getattr(cell, "is_merge_origin", False):
                rowspan = max(1, int(getattr(cell, "span_height", 1) or 1))
                colspan = max(1, int(getattr(cell, "span_width", 1) or 1))
                if rowspan > 1 or colspan > 1:
                    spans[(r_index, c_index)] = (rowspan, colspan)
        rows.append(cells)
    return TableBlock(page_number=page, page_label=page_label, html=table_html(rows, spans))


def _shape_links(shape: Any, slide: Any) -> list[str]:
    """形状上的超链接目标。

    目标从 OOXML 关系表直读，**必须过 `sanitize_url`**——文档里的
    `javascript:` / `vbscript:` / `data:text/html` 会原样落进
    `extra.pumice__blocks[].links`，前端一点就执行（NFR-SEC-9）。
    """
    links: list[str] = []
    try:
        rels = slide.part.rels
    except Exception:  # noqa: BLE001 - 关系缺失不影响正文
        return links
    try:
        nodes = shape._element.iter(_q("a:hlinkClick"))
    except Exception:  # noqa: BLE001 - 非 drawing 形状无超链接
        return links
    for node in nodes:
        rid = node.get(_q("r:id"))
        if not rid:
            continue
        try:
            target = str(rels[rid].target_ref or "")
        except Exception:  # noqa: BLE001 - 关系缺失跳过
            continue
        safe = sanitize_url(target)
        if safe and safe not in links:
            links.append(safe)
    return links


def _chart_text(chart: Any, warnings: list[str]) -> str:
    lines: list[str] = []
    title = ""
    try:
        if chart.has_title and chart.chart_title is not None:
            title = str(chart.chart_title.text_frame.text or "").strip()
    except Exception:  # noqa: BLE001 - chart title 缺失不影响数据
        title = ""
    kind = str(getattr(chart, "chart_type", "") or "")
    lines.append(f"[Chart:{kind}]" + (f" {title}" if title else ""))
    count = 0
    try:
        plots = list(chart.plots)
    except Exception:  # noqa: BLE001 - 无 plots 时只保留标题
        plots = []
    for plot in plots:
        try:
            categories = list(getattr(plot, "categories", []) or [])
        except Exception:  # noqa: BLE001 - 分类缺失不影响系列值
            categories = []
        if categories:
            labels = [str(getattr(c, "label", c) or "") for c in categories]
            count += len(labels)
            if count > _MAX_CHART_POINTS:
                warnings.append("pptx_chart_points_truncated")
                return "\n".join(lines)
            lines.append("categories: " + ", ".join(labels))
        for series in plot.series:
            values = list(series.values)
            count += len(values)
            if count > _MAX_CHART_POINTS:
                warnings.append("pptx_chart_points_truncated")
                return "\n".join(lines)
            name = str(series.name or "").strip()
            rendered = ", ".join("" if v is None else str(v) for v in values)
            lines.append(f"{name}: {rendered}")
    return "\n".join(lines)


def _smartart_or_ole_text(shape: Any) -> str:
    """未被 text_frame 覆盖的 SmartArt/OLE 文本。"""
    parts: list[str] = []
    try:
        for node in shape._element.iter(_q("a:t")):
            text = (node.text or "").strip()
            if text:
                parts.append(text)
    except Exception:  # noqa: BLE001 - 非 drawing 形状忽略
        return ""
    return "\n".join(parts)


def _comments_by_slide(archive: Any) -> dict[int, list[str]]:
    result: dict[int, list[str]] = {}
    for name in sorted(archive.namelist()):
        match = re.match(r"ppt/comments/comment(\d+)\.xml$", name, re.IGNORECASE)
        if not match:
            continue
        slide_index = int(match.group(1)) - 1
        try:
            root = parse_xml_bytes(archive.read(name))
        except ParseError:
            continue
        texts: list[str] = []
        for node in root.iter(_q("p:cm")):
            text = "".join(t.text or "" for t in node.iter(_q("a:t"))).strip()
            if text:
                author = node.get("authorId")
                texts.append(f"[comment author={author}] {text}" if author else text)
        if texts:
            result[slide_index] = texts
    return result


def _ole_embeddings(archive: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for info in archive.infolist():
        lower = info.filename.lower()
        if lower.startswith("ppt/embeddings/") and (
            lower.endswith(".bin") or lower.endswith(".xlsx") or lower.endswith(".docx")
        ):
            found.append(
                {
                    "name": info.filename.rsplit("/", 1)[-1],
                    "bytes": int(info.file_size),
                }
            )
    return found


def parse_pptx(data: bytes, ctx: EngineContext) -> list[PageResult]:
    from pptx import Presentation

    archive = open_zip_safely(data)
    try:
        precheck_xml_parts(archive, ("ppt/", "docProps/"))
    except Exception:
        archive.close()
        raise
    try:
        presentation = Presentation(BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - 损坏 OOXML 统一收敛
        archive.close()
        raise ParseError("corrupt", "pptx 结构无法解析") from exc

    slide_w = float(presentation.slide_width or 0)
    slide_h = float(presentation.slide_height or 0)
    comments = _comments_by_slide(archive)
    embeddings = _ole_embeddings(archive)
    # M12：文档属性（docProps/core.xml + app.xml）。archive 关之前读。
    properties = docprops(archive)
    archive.close()

    results: list[PageResult] = []
    for index, slide in enumerate(presentation.slides):
        if index >= _MAX_SLIDES:
            break
        page_label = str(index + 1)
        warnings: list[str] = []
        # 截断要结构化上报（baseline mark_truncated）：warnings 是给人看的，
        # truncate_reasons 进 Diagnostics.truncated。
        truncate_reasons: list[str] = []
        hidden = str(slide._element.get("show", "1")).lower() in {"0", "false"}
        if hidden:
            warnings.append(f"pptx_hidden_slide:{index}")
        blocks: list[ContentBlock] = []
        meta: list[dict[str, Any]] = []
        offset = 0
        # 推进 offset 的文本序列——每页独立基底（offset 在 slide 循环内重置）。
        span_texts: list[str] = []
        # 标题占位符：它的文本要标 content_origin="title"（Core Schema 核心字段）
        title_element_id: int | None = None
        try:
            title_shape = slide.shapes.title
            if title_shape is not None:
                title_element_id = id(title_shape._element)
        except Exception:  # noqa: BLE001 - 无标题版式
            title_element_id = None

        def add_text(
            text: str,
            info: dict[str, Any],
            bbox: BBox | None,
            content_origin: str = "body",
            heading_level: int | None = None,
        ) -> None:
            nonlocal offset
            if not text.strip():
                return
            blocks.append(
                TextBlock(
                    page_number=index,
                    page_label=page_label,
                    text=text.strip(),
                    char_start=offset,
                    char_end=offset + utf16_len(text.strip()),
                    **PARSED_BLOCKS_FIELDS,
                    bbox=bbox,
                    content_origin=content_origin,  # type: ignore[arg-type]
                    heading_level=heading_level,
                )
            )
            meta.append({"index": len(blocks) - 1, **info})
            span_texts.append(text.strip())
            offset += utf16_len(text.strip()) + 1

        flat = _flatten_shapes(slide.shapes)
        flat.sort(key=lambda item: (item[1][1], item[1][0]))

        for shape, (left, top, width, height) in flat:
            if len(blocks) >= _MAX_BLOCKS:
                warnings.append("pptx_block_limit")
                truncate_reasons.append("pptx_block_limit")
                break
            box = _bbox(left, top, width, height, slide_w, slide_h)
            shape_type = getattr(shape, "shape_type", None)
            type_value = int(shape_type) if shape_type is not None else -1
            links = _shape_links(shape, slide)
            blocks_before = len(blocks)

            # 表格：python-pptx 的 shape.table 在不含表格的形状上会抛 ValueError
            has_table = False
            try:
                has_table = bool(getattr(shape, "has_table", False))
            except Exception:  # noqa: BLE001 - 非图形框形状没有 has_table
                has_table = False
            if has_table:
                try:
                    table = shape.table
                except Exception:  # noqa: BLE001 - 损坏表格按普通形状处理
                    table = None
                if table is not None:
                    block = _table_block(table, index, page_label)
                    if block is not None:
                        blocks.append(block.model_copy(update={"bbox": box}))
                        table_info: dict[str, Any] = {
                            "index": len(blocks) - 1,
                            "kind": "table",
                            "shape": getattr(shape, "name", ""),
                        }
                        if links:
                            table_info["links"] = links
                        meta.append(table_info)
                    continue

            # 图表
            if getattr(shape, "has_chart", False):
                try:
                    text = _chart_text(shape.chart, warnings)
                except Exception:  # noqa: BLE001 - 图表损坏不拖垮整页
                    warnings.append(f"pptx_chart_failed:{index}")
                    text = ""
                if text:
                    chart_info: dict[str, Any] = {
                        "kind": "chart",
                        "shape": getattr(shape, "name", ""),
                    }
                    if links:
                        chart_info["links"] = links
                    add_text(text, chart_info, box)
                continue

            # 图片
            if type_value == 13:  # PICTURE
                try:
                    blob = shape.image.blob
                    caption = str(shape.name or "").strip() or None
                    blocks.append(
                        ImageBlock(
                            page_number=index,
                            page_label=page_label,
                            image_id=_image_id(blob),
                            caption=caption,
                            bbox=box,
                        )
                    )
                    image_info: dict[str, Any] = {
                        "index": len(blocks) - 1,
                        "kind": "image",
                        "caption": caption,
                    }
                    if links:
                        image_info["links"] = links
                    meta.append(image_info)
                except Exception:  # noqa: BLE001 - 图片缺失跳过
                    warnings.append(f"pptx_image_skipped:{index}")
                continue

            # 文本
            text_frame = getattr(shape, "text_frame", None)
            text = ""
            if text_frame is not None:
                text = str(text_frame.text or "").strip()
            if not text:
                fallback = _smartart_or_ole_text(shape)
                if fallback:
                    prefix = "[SmartArt]" if type_value == 15 else "[OLE]"
                    text = f"{prefix}\n{fallback}"
            if text:
                is_title = title_element_id is not None and id(shape._element) == title_element_id
                text_info: dict[str, Any] = {
                    "kind": "title" if is_title else "text",
                    "shape": getattr(shape, "name", ""),
                    "shape_type": type_value,
                }
                if links:
                    text_info["links"] = links
                if is_title:
                    # 幻灯片标题是顶级标题，没有序号层级——给 1 级。
                    add_text(text, text_info, box, content_origin="title", heading_level=1)
                else:
                    add_text(text, text_info, box)

            # 未知 / 无内容形状：不许静默跳过（research/16 §2.3 事故 8）。
            # 已知类型都在上面 continue 掉了，走到这里且没产出块 = 没处理。
            if len(blocks) == blocks_before:
                warnings.append(f"pptx_shape_skipped:{type_value}")

        # 备注
        notes_text = ""
        try:
            if slide.has_notes_slide and slide.notes_slide is not None:
                frame = slide.notes_slide.notes_text_frame
                if frame is not None:
                    notes_text = str(frame.text or "").strip()
        except Exception:  # noqa: BLE001 - 备注缺失不影响正文
            notes_text = ""
        if notes_text:
            # notes 与 comments 是注解性质的内容，不能标成正文——否则消费方
            # 按 content_origin 过滤正文时会把演讲者备注混进去。
            # 用各自的槽位（schema 1.2.0）：演讲者备注不是脚注注释，
            # 批注也不是——压进 footnote 会把幻灯片备注混进引用注释区。
            add_text(notes_text, {"kind": "notes", "source": "notes"}, None, content_origin="notes")

        # 批注
        for comment in comments.get(index, []):
            add_text(comment, {"kind": "comment", "source": "comments"}, None, content_origin="comment")

        page_blocks = tuple(blocks)
        extra = {
            "pumice__blocks": {str(index): meta},
            "engine__pptx_pages": {
                str(index): {
                    "hidden": hidden,
                    "blocks": len(page_blocks),
                }
            },
        }
        if index == 0:
            if properties:
                # 落 extra 不进核心 schema——文档属性是开放集合。
                extra["engine__docprops"] = properties
            extra["engine__pptx"] = {
                "slide_count": len(presentation.slides),
                "embeddings": len(embeddings),
                "hidden_slides": [
                    slide_index
                    for slide_index, item in enumerate(presentation.slides)
                    if str(item._element.get("show", "1")).lower() in {"0", "false"}
                ],
            }
            if embeddings:
                extra["engine__pptx_embeddings"] = embeddings
        results.append(
            PageResult(
                page_number=index,
                blocks=attach_basis(page_blocks, span_texts),
                engine_id="office-pptx",
                warnings=tuple(warnings),
                extra=extra,
                truncate_reasons=tuple(
                    dict.fromkeys(
                        truncate_reasons
                        + [
                            reason
                            for reason in ("pptx_chart_points_truncated",)
                            if reason in warnings
                        ]
                    )
                ),
            )
        )
    return results


register(
    PluginSpec(
        name="office-pptx",
        formats=frozenset({"pptx"}),
        license_id="MIT",
        dependencies=("pptx",),
        handler=parse_pptx,
        egress=(),
        install_hint="pip install python-pptx",
        resource_limits={"max_slides": _MAX_SLIDES, "max_blocks": _MAX_BLOCKS},
        capabilities=frozenset(
            {"native_structure", "table_structure", "image_region", "bbox"}
        ),
        cost_class="fast",
        page_select="none",
    )
)
