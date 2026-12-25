"""PDF Markdown → Pumice 块转换与定位文本用途的纯函数。

`pdf-inspector` 的 Markdown 输出只做展示；进入 Pumice 契约前必须拆成
`TextBlock` / `TableBlock`，表格转 HTML 主形式（ADR-003）。管道表不携带
合并信息，因此这里只做确定性转换，不伪造 rowspan/colspan。
"""

from __future__ import annotations

import re
from html import unescape

from pumice.plugins.common import (
    PARSED_BLOCKS_FIELDS,
    attach_basis,
    table_html,
    utf16_len,
)
from pumice.schema import TableBlock, TextBlock

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+")
_LIST = re.compile(r"^\s{0,3}(?:[-*+]|\d{1,3}[.)])\s+")
_PIPE_SPLIT = re.compile(r"(?<!\\)\|")
_TABLE_SEP_CELL = re.compile(r"^:?-{2,}:?$")
_TAG = re.compile(r"<[^>]+>")


def _strip_pipe_row(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    cells = [cell.replace("\\|", "|").strip() for cell in _PIPE_SPLIT.split(text)]
    return cells


def _is_separator(line: str) -> bool:
    if "|" not in line:
        return False
    cells = _strip_pipe_row(line)
    return bool(cells) and all(_TABLE_SEP_CELL.match(cell) for cell in cells)


def table_from_markdown(lines: list[str]) -> TableBlock | None:
    """把 Markdown 管道表转 TableBlock；不是合法管道表返回 None。"""
    if len(lines) < 2:
        return None
    if not lines[0].strip().startswith("|") or not _is_separator(lines[1]):
        return None
    rows: list[list[str]] = []
    for line in lines[:1] + lines[2:]:
        if not line.strip().startswith("|"):
            continue
        rows.append(_strip_pipe_row(line))
    if not rows:
        return None
    width = max(len(row) for row in rows)
    for row in rows:
        if len(row) < width:
            row.extend([""] * (width - len(row)))
    while width and all(row[width - 1] == "" for row in rows):
        width -= 1
    if width == 0:
        return None
    rows = [row[:width] for row in rows]
    return TableBlock(page_number=0, html=table_html(rows))


def parse_markdown_blocks(
    markdown: str, page_number: int, page_label: str | None = None
) -> list[TextBlock | TableBlock]:
    """Markdown -> Pumice 块。保留顺序，段落内保留换行。

    **标题层级直接来自 Markdown 的 `#` 标记**——pdf-inspector 的 Markdown
    是布局模型的判定结果（它认得标题并加上 `#`），比从字号反推可靠得多。
    字号推断只作为 Markdown 没给标记时的兜底（见 `headings` 模块）。

    `page_label` 是文档自带的标签（`/PageLabels`，M2）；不给则回落
    `str(page_number + 1)`——既有口径。
    """
    label = page_label or str(page_number + 1)
    lines = markdown.splitlines()
    blocks: list[TextBlock | TableBlock] = []
    paragraph: list[str] = []
    offset = 0
    # 推进 offset 的文本序列——`attach_basis` 按它算本页的 parsed_blocks 基底。
    span_texts: list[str] = []

    def flush(origin: str = "body", heading_level: int | None = None) -> None:
        nonlocal paragraph, offset
        text = "\n".join(line for line in paragraph if line.strip()).strip()
        paragraph = []
        if not text:
            return
        blocks.append(
            TextBlock(
                page_number=page_number,
                page_label=label,
                text=text,
                char_start=offset,
                char_end=offset + utf16_len(text),
                **PARSED_BLOCKS_FIELDS,
                content_origin=origin,  # type: ignore[arg-type]
                heading_level=heading_level,
            )
        )
        span_texts.append(text)
        offset += utf16_len(text) + 1

    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            flush()
            index += 1
            continue
        if line.strip().startswith("|"):
            table_lines = [line]
            index += 1
            while index < len(lines) and lines[index].strip().startswith("|"):
                table_lines.append(lines[index])
                index += 1
            table = table_from_markdown(table_lines)
            if table is not None:
                flush()
                blocks.append(
                    TableBlock(
                        page_number=page_number,
                        page_label=label,
                        html=table.html,
                    )
                )
                continue
            paragraph.extend(table_lines)
            continue
        heading = _HEADING.match(line)
        if heading:
            flush()
            level = len(heading.group(0).strip())
            paragraph.append(_HEADING.sub("", line).strip())
            flush(origin="title", heading_level=level)
            index += 1
            continue
        if _LIST.match(line):
            flush()
            paragraph.append(_LIST.sub("", line).strip())
            flush(origin="list")
            index += 1
            continue
        paragraph.append(line.strip())
        index += 1
    flush()
    return list(attach_basis(blocks, span_texts))


def blocks_text(block: TextBlock | TableBlock) -> str:
    """块的纯文本视图，用于 bbox 对齐与匹配。"""
    if isinstance(block, TextBlock):
        return block.text
    return unescape(_TAG.sub(" ", block.html))


def squash(text: str) -> str:
    """去掉全部空白，降低跨行/空格差异对文本匹配的影响。"""
    return re.sub(r"\s+", "", text)
