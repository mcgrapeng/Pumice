"""DOCX 结构直读插件（OOXML，主路径）。

只做结构直读：标题/列表层级写入 `pumice__blocks` 元数据（不改 Core Schema
字段面）；表格读 `gridSpan`/`vMerge` 与省略格，输出带 rowspan/colspan 的
HTML 主形式；脚注/尾注/批注/页眉页脚按来源追加，不静默丢弃。
"""

from __future__ import annotations

import re
from io import BytesIO
from typing import Any

from pumice.errors import ParseError
from pumice.headings import MAX_HEADING_LEVEL
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import (
    PARSED_BLOCKS_FIELDS,
    apply_render_locations,
    attach_basis,
    docprops,
    image_id,
    open_zip_safely,
    precheck_xml_parts,
    read_xml_part,
    sanitize_url,
    table_html,
    utf16_len,
)
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import ContentBlock, ImageBlock, TableBlock, TextBlock

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_NS = {"w": _W, "a": _A, "r": _R, "wp": _WP, "m": _M}
_MAX_BLOCKS = 50_000
_MAX_CELLS = 2_000_000


def _q(tag: str) -> str:
    prefix, local = tag.split(":", 1)
    return f"{{{_NS[prefix]}}}{local}"


def _text_of(element: Any) -> str:
    """取 OOXML 文本：w:t + 制表/换行 + OMML 文本；忽略删除文本。"""
    parts: list[str] = []

    def walk(node: Any) -> None:
        tag = node.tag
        if tag == _q("w:t") or tag == _q("m:t"):
            parts.append(node.text or "")
            return
        if tag == _q("w:tab"):
            parts.append("\t")
            return
        if tag in (_q("w:br"), _q("w:cr")):
            parts.append("\n")
            return
        if tag == _q("w:delText"):
            return
        for child in node:
            walk(child)

    walk(element)
    return "".join(parts)


def _revision_text(element: Any) -> str:
    """修订节点里的文本：**包括** `w:delText`。

    与 `_text_of` 的差别就是这一个标签——`_text_of` 给正文用（= 接受修订后的
    视图：插入保留、删除丢弃），这里给修订明细用（要看到被删掉的原文）。
    """
    parts: list[str] = []
    for node in element.iter():
        tag = node.tag
        if tag in (_q("w:t"), _q("w:delText"), _q("m:t")):
            parts.append(node.text or "")
    return "".join(parts)


def _revisions_of(element: Any) -> list[dict[str, Any]]:
    """段落里的修订明细：`w:ins`（插入）与 `w:del`（删除）。

    落 `extra.pumice__revisions`，**不进核心 schema**（research/19 M5）——新增
    `ContentOrigin` 值要动 schema，而修订是文档的审阅痕迹、正文之外的旁路信息：
    RAG 检索要的是「接受修订后的正文」，不是「谁在什么时候删了什么」。

    正文口径不变：插入的文本照常进块（现状如此），删除的文本不进块（现状如此）。
    此前两者的差别**完全不可见**——插入与普通正文混在一起、删除的原文直接消失，
    消费方拿到的文档像是「本来就这样」，无从知道它被改过。

    `w:ins` / `w:del` 的 author/date 是可选属性，缺了就给 `None`（不猜）。
    """
    found: list[dict[str, Any]] = []
    for kind in ("w:ins", "w:del"):
        for node in element.iter(_q(kind)):
            text = _revision_text(node).strip()
            if not text:
                continue
            found.append(
                {
                    "kind": "insert" if kind == "w:ins" else "delete",
                    "text": text,
                    "author": node.get(_q("w:author")) or None,
                    "date": node.get(_q("w:date")) or None,
                    "id": node.get(_q("w:id")) or None,
                }
            )
    return found


def _cell_text(tc: Any) -> str:
    chunks: list[str] = []
    for child in tc:
        if child.tag == _q("w:p"):
            text = _text_of(child).strip()
            if text:
                chunks.append(text)
        elif child.tag == _q("w:tbl"):
            rows: list[str] = []
            for tr in child.findall(_q("w:tr")):
                row_cells = [_cell_text(tc).replace("\n", " ") for tc in tr.findall(_q("w:tc"))]
                if any(cell.strip() for cell in row_cells):
                    rows.append(" | ".join(row_cells))
            text = "\n".join(rows).strip()
            if text:
                chunks.append(text)
    return "\n".join(chunks)


def _table_rows(tbl: Any, warnings: list[str]) -> tuple[list[list[str]], dict[tuple[int, int], tuple[int, int]]]:
    rows: list[list[str]] = []
    spans: dict[tuple[int, int], tuple[int, int]] = {}
    carry: dict[int, tuple[int, int]] = {}
    cell_count = 0
    for r_index, tr in enumerate(tbl.findall(_q("w:tr"))):
        tr_pr = tr.find(_q("w:trPr"))
        before = 0
        after = 0
        if tr_pr is not None:
            node = tr_pr.find(_q("w:gridBefore"))
            if node is not None:
                try:
                    before = max(0, int(node.get(_q("w:val"), "0") or 0))
                except ValueError:
                    before = 0
            node = tr_pr.find(_q("w:gridAfter"))
            if node is not None:
                try:
                    after = max(0, int(node.get(_q("w:val"), "0") or 0))
                except ValueError:
                    after = 0
        cells: list[str] = [""] * before
        new_carry: dict[int, tuple[int, int]] = {}
        col = before
        for tc in tr.findall(_q("w:tc")):
            tc_pr = tc.find(_q("w:tcPr"))
            colspan = 1
            v_merge = None
            if tc_pr is not None:
                span_node = tc_pr.find(_q("w:gridSpan"))
                if span_node is not None:
                    colspan = max(1, int(span_node.get(_q("w:val"), "1") or 1))
                v_node = tc_pr.find(_q("w:vMerge"))
                if v_node is not None:
                    v_merge = v_node.get(_q("w:val"), "continue")
            cell_count += colspan
            if cell_count > _MAX_CELLS:
                raise ParseError("too_large", "DOCX 表格单元超出上限")
            if len(cells) < col + colspan:
                cells.extend([""] * (col + colspan - len(cells)))
            origin = None
            if v_merge == "continue":
                for merge_col in range(col, col + colspan):
                    if merge_col in carry:
                        origin = carry[merge_col]
                        break
            if origin is not None:
                old_span = spans.get(origin, (1, 1))
                spans[origin] = (old_span[0] + 1, max(old_span[1], colspan))
                for merge_col in range(col, col + colspan):
                    new_carry[merge_col] = origin
            else:
                text = _cell_text(tc)
                cells[col] = text
                if tc.find(_q("w:tbl")) is not None:
                    warnings.append(f"nested_table_flattened:{r_index}")
                if colspan > 1:
                    spans[(r_index, col)] = (1, colspan)
                if v_merge == "restart":
                    for merge_col in range(col, col + colspan):
                        new_carry[merge_col] = (r_index, col)
            col += colspan
        if after:
            cells.extend([""] * after)
        rows.append(cells)
        carry = new_carry
    return rows, spans


def _style_name(paragraph: Any) -> str:
    try:
        return (paragraph.style.name or "").strip()
    except Exception:  # noqa: BLE001 - 样式缺失不阻断正文
        return ""


def _style_name_cached(paragraph: Any, style_index: dict[str, str]) -> str:
    """读段落样式名，但不走 python-docx 的样式查找。

    ``paragraph.style`` 在 python-docx 里每次都要线性搜样式表（O(样式数)），
    1000 段的文档要花掉解析耗时的三分之二。样式名只用来判标题层级，
    而样式 id 就在段落的 ``w:pPr/w:pStyle`` 里——直接读它，再按需解析名字。
    """
    element = getattr(paragraph, "_p", None)
    if element is None:
        return _style_name(paragraph)
    p_pr = element.find(_q("w:pPr"))
    if p_pr is None:
        return ""
    p_style = p_pr.find(_q("w:pStyle"))
    if p_style is None:
        return ""
    style_id = p_style.get(_q("w:val")) or ""
    if not style_id:
        return ""
    cached = style_index.get(style_id)
    if cached is not None:
        return cached
    try:
        name = (paragraph.style.name or "").strip()
    except Exception:  # noqa: BLE001 - 样式缺失不阻断正文
        name = ""
    style_index[style_id] = name
    return name


def _heading_level(p_element: Any, style_name: str) -> int | None:
    match = re.match(r"(?i)heading\s*([1-9])", style_name)
    if match:
        # "Heading 7".."Heading 9" 存在，但 Core Schema 的 heading_level
        # 是 1..6（HTML h1..h6 口径）——超出就截到 6，否则 TextBlock 校验失败。
        return min(int(match.group(1)), MAX_HEADING_LEVEL)
    if style_name.lower() == "title":
        return 1
    p_pr = p_element.find(_q("w:pPr"))
    if p_pr is not None:
        outline = p_pr.find(_q("w:outlineLvl"))
        if outline is not None:
            try:
                level = int(outline.get(_q("w:val"), "9"))
            except ValueError:
                level = 9
            if 0 <= level <= 8:
                return min(level + 1, MAX_HEADING_LEVEL)
    return None


#: 列表样式的名字前缀（Word 自带样式 + 常见本地化名）。
_LIST_STYLE_PREFIXES = ("list bullet", "list number", "list paragraph", "列表")


def _list_meta(
    p_element: Any, style_name: str = ""
) -> tuple[str | None, int | None]:
    """列表信息：段落自身没有 `w:numPr` 时按样式名判定。

    Word 把项目符号/编号定义在**样式**上（"List Bullet" / "List Number"），
    段落只引用样式 id——只看段落自己的 `w:numPr` 会把所有样式化列表项漏掉，
    于是它们被当成正文（content_origin="body"，research/16 §2.4-1）。

    样式名走调用方已解析并缓存的 `style_name`（见 `_style_name_cached`），
    不在这里调 `paragraph.style`——那是 O(样式数) 的查找，1000 段文档会慢
    三分之二（该函数 docstring 已说明）。
    """
    p_pr = p_element.find(_q("w:pPr"))
    num_pr = p_pr.find(_q("w:numPr")) if p_pr is not None else None
    if num_pr is None:
        lowered = style_name.lower()
        if not any(lowered.startswith(prefix) for prefix in _LIST_STYLE_PREFIXES):
            return None, None
        return "list", 1
    ilvl = num_pr.find(_q("w:ilvl"))
    level = 1
    if ilvl is not None:
        try:
            level = max(1, int(ilvl.get(_q("w:val"), "0")) + 1)
        except ValueError:
            level = 1
    return "list", level


def _links(p_element: Any, document: Any) -> list[str]:
    """段落里的超链接目标。

    目标从 OOXML 关系表直读，**必须过 `sanitize_url`**——文档里的
    `javascript:` / `vbscript:` / `data:text/html` 会原样落进
    `extra.pumice__blocks[].links`，前端一点就执行（NFR-SEC-9）。
    """
    targets: list[str] = []
    for link in p_element.iter(_q("w:hyperlink")):
        rid = link.get(_q("r:id"))
        if not rid:
            continue
        try:
            target = document.part.rels[rid].target_ref
        except Exception:  # noqa: BLE001 - 关系缺失跳过
            continue
        safe = sanitize_url(str(target) if target else None)
        if safe and safe not in targets:
            targets.append(safe)
    return targets


def _images(p_element: Any, document: Any) -> list[tuple[str, str | None]]:
    """按 drawing/pict 逐项取图片与替代文本，避免多图共用首个 caption。"""
    found: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    containers = list(p_element.iter(_q("w:drawing"))) + list(p_element.iter(_q("w:pict")))
    for container in containers:
        caption = None
        for doc_pr in container.iter(_q("wp:docPr")):
            value = doc_pr.get("descr") or doc_pr.get("title")
            if value:
                caption = str(value)
                break
        rids: list[str] = []
        for node in container.iter(_q("a:blip")):
            rid = node.get(_q("r:embed"))
            if rid:
                rids.append(rid)
        for node in container.iter():
            if node.tag.endswith("}imagedata"):
                rid = node.get(_q("r:id"))
                if rid:
                    rids.append(rid)
        for rid in rids:
            if rid in seen:
                continue
            seen.add(rid)
            try:
                blob = document.part.rels[rid].target_part.blob
            except Exception:  # noqa: BLE001 - 图片缺失不影响文本
                continue
            found.append((image_id(blob), caption))
    return found


def _iter_body(parent: Any):
    for child in parent.iterchildren():
        if child.tag in (_q("w:p"), _q("w:tbl")):
            yield child
        elif child.tag == _q("w:sdt"):
            content = child.find(_q("w:sdtContent"))
            if content is not None:
                yield from _iter_body(content)


def parse_docx(data: bytes, ctx: EngineContext) -> list[PageResult]:
    import docx
    from docx.text.paragraph import Paragraph

    archive = open_zip_safely(data)
    try:
        precheck_xml_parts(archive, ("word/", "docProps/"))
    except Exception:
        archive.close()
        raise
    try:
        document = docx.Document(BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - 损坏 OOXML 统一收敛
        archive.close()
        raise ParseError("corrupt", "docx 结构无法解析") from exc

    blocks: list[ContentBlock] = []
    meta: list[dict[str, Any]] = []
    warnings: list[str] = []
    # 截断要结构化上报（baseline mark_truncated）：warnings 是给人看的，
    # truncate_reasons 进 Diagnostics.truncated（research/16 §2.1 的缺口）。
    truncate_reasons: list[str] = []
    offset = 0
    # 推进 offset 的文本序列——`attach_basis` 按它算 parsed_blocks 基底。
    span_texts: list[str] = []
    # 修订明细（M5）：{块下标: [修订...]}。正文保持「接受修订后」的视图不变。
    revisions: dict[int, list[dict[str, Any]]] = {}

    def add_text(
        text: str,
        extra: dict[str, Any],
        page_label: str = "1",
        content_origin: str = "body",
        heading_level: int | None = None,
    ) -> None:
        nonlocal offset
        # content_origin / heading_level 是 Core Schema 的核心字段（RAG chunk
        # 切分的判据）——不填的话消费方按「标题」过滤会漏掉 DOCX 全部标题，
        # 只把信息留在 extra.pumice__blocks 里是给调试看的，不是契约。
        blocks.append(
            TextBlock(
                page_number=0,
                page_label=page_label,
                text=text,
                char_start=offset,
                char_end=offset + utf16_len(text),
                **PARSED_BLOCKS_FIELDS,
                content_origin=content_origin,  # type: ignore[arg-type]
                heading_level=heading_level,
            )
        )
        entry = {"index": len(blocks) - 1, "kind": "paragraph", **extra}
        meta.append(entry)
        span_texts.append(text)
        offset += utf16_len(text) + 1

    style_index: dict[str, str] = {}
    for child in _iter_body(document.element.body):
        if len(blocks) >= _MAX_BLOCKS:
            warnings.append("docx_block_limit")
            truncate_reasons.append("docx_block_limit")
            break
        if child.tag == _q("w:tbl"):
            rows, spans = _table_rows(child, warnings)
            if not rows:
                continue
            blocks.append(
                TableBlock(page_number=0, page_label="1", html=table_html(rows, spans))
            )
            meta.append({"index": len(blocks) - 1, "kind": "table"})
            continue
        paragraph = Paragraph(child, document)
        text = _text_of(child).strip()
        # 修订要挂在这个段落产出的块上；正文口径不变（插入进块、删除不进块）。
        para_revisions = _revisions_of(child)
        if not text:
            for image_idx, caption in _images(child, document):
                blocks.append(ImageBlock(page_number=0, image_id=image_idx, caption=caption))
                meta.append({"index": len(blocks) - 1, "kind": "image", "caption": caption})
            # 整段被删（正文里只剩 w:delText）：没有正文块可挂，记到 -1 兜底槽。
            # 否则这条修订会静默消失——这正是 M5 要补的「删除完全不可见」。
            if para_revisions:
                revisions.setdefault(-1, []).extend(para_revisions)
            continue
        style = _style_name_cached(paragraph, style_index)
        heading = _heading_level(child, style)
        list_kind, list_level = _list_meta(child, style)
        info: dict[str, Any] = {"source": "body"}
        origin = "body"
        if heading is not None:
            info.update({"kind": "heading", "heading_level": heading, "style": style})
            origin = "title"
        elif list_kind:
            info.update({"kind": "list", "list_level": list_level})
            origin = "list"
        links = _links(child, document)
        if links:
            info["links"] = links
        # heading_level 只能在 content_origin='title' 时给（schema 的互斥校验）
        add_text(text, info, content_origin=origin, heading_level=heading)
        if para_revisions:
            revisions[len(blocks) - 1] = para_revisions
        for img_id, caption in _images(child, document):
            blocks.append(ImageBlock(page_number=0, image_id=img_id, caption=caption))
            meta.append({"index": len(blocks) - 1, "kind": "image", "caption": caption})

    # 附属部件：脚注、尾注、批注、页眉页脚。按来源追加，不静默丢弃。
    for part_name, kind, source in (
        ("word/footnotes.xml", "footnote", "footnote"),
        ("word/endnotes.xml", "endnote", "endnote"),
        ("word/comments.xml", "comment", "comment"),
    ):
        root = read_xml_part(archive, part_name)
        if root is None:
            continue
        tag = {"footnote": _q("w:footnote"), "endnote": _q("w:endnote"), "comment": _q("w:comment")}[kind]
        for node in root.iter(tag):
            text = _text_of(node).strip()
            if not text:
                continue
            info = {"kind": kind, "source": source}
            if kind == "comment":
                info["author"] = node.get(_q("w:author")) or ""
            # 脚注/尾注/批注是独立来源，不能标成正文（消费方按 origin 过滤）。
            # 尾注与批注各有自己的槽位（schema 1.2.0）：尾注在文末，批注是
            # 审阅意见，都与页底脚注不同——合成一个 footnote 会让消费方分不清。
            note_origin = {
                "footnote": "footnote",
                "endnote": "endnote",
                "comment": "comment",
            }[kind]
            add_text(text, info, content_origin=note_origin)
    for part_name in sorted(archive.namelist()):
        if not (part_name.startswith("word/header") or part_name.startswith("word/footer")):
            continue
        if not part_name.endswith(".xml"):
            continue
        root = read_xml_part(archive, part_name)
        if root is None:
            continue
        source = "header" if "header" in part_name else "footer"
        texts = [_text_of(p).strip() for p in root.iter(_q("w:p"))]
        merged = "\n".join(t for t in texts if t).strip()
        if merged:
            add_text(
                merged,
                {"kind": "furniture", "source": source},
                content_origin=source,  # "header" | "footer"
            )
    # M12：文档属性（docProps/core.xml + app.xml）。archive 关之前读。
    properties = docprops(archive)
    archive.close()

    apply_render_locations(data, blocks, ctx, warnings)
    extra = {
        "pumice__blocks": meta,
        "engine__docx": {
            "blocks": len(blocks),
            "tables": sum(1 for b in blocks if isinstance(b, TableBlock)),
            "images": sum(1 for b in blocks if isinstance(b, ImageBlock)),
        },
    }
    if properties:
        # 落 extra 不进核心 schema——文档属性是开放集合，塞进 ParsedFile 会让
        # 契约跟着每个 Office 版本的字段表漂。
        extra["engine__docprops"] = properties
    if revisions:
        # M5：修订明细。键是块下标（-1 = 整段被删、没有正文块可挂）。
        extra["pumice__revisions"] = {
            str(index): items for index, items in sorted(revisions.items())
        }
    return [
        PageResult(
            page_number=0,
            blocks=attach_basis(blocks, span_texts),
            engine_id="office-docx",
            warnings=tuple(dict.fromkeys(warnings)),
            extra=extra,
            truncate_reasons=tuple(dict.fromkeys(truncate_reasons)),
        )
    ]


register(
    PluginSpec(
        name="office-docx",
        formats=frozenset({"docx"}),
        license_id="MIT",
        dependencies=("docx",),
        handler=parse_docx,
        egress=(),
        install_hint="pip install python-docx",
        resource_limits={"max_blocks": _MAX_BLOCKS, "max_cells": _MAX_CELLS},
        capabilities=frozenset({"native_structure", "table_structure", "image_region"}),
        cost_class="fast",
        page_select="none",
    )
)
