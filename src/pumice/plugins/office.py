"""Office 结构直读插件（ADR-002 Office 约束：主路径结构直读）。

渲染识别只作显式降级，由格式表里的降级链触发，不在这里混进来。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from html import escape
from io import BytesIO
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TableBlock, TextBlock


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _table_html(rows: Iterable[Sequence[str]]) -> str:
    parts = ["<table>"]
    for row in rows:
        parts.append("<tr>")
        for cell in row:
            parts.append(f"<td>{escape(cell)}</td>")
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


def parse_docx(data: bytes, ctx: EngineContext) -> list[PageResult]:
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(BytesIO(data))
    except Exception as exc:
        raise ParseError("corrupt", "docx 结构无法解析") from exc

    blocks: list[TextBlock | TableBlock] = []
    offset = 0
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            text = Paragraph(child, document).text.strip()
            if not text:
                continue
            blocks.append(
                TextBlock(
                    page_number=0,
                    text=text,
                    char_start=offset,
                    char_end=offset + _utf16_len(text),
                    char_basis="utf16",
                )
            )
            offset += _utf16_len(text) + 1
        elif child.tag == qn("w:tbl"):
            rows = [[cell.text.strip() for cell in row.cells] for row in Table(child, document).rows]
            blocks.append(TableBlock(page_number=0, html=_table_html(rows)))
    return [PageResult(page_number=0, blocks=tuple(blocks), engine_id="office-docx")]


def parse_pptx(data: bytes, ctx: EngineContext) -> list[PageResult]:
    from pptx import Presentation

    try:
        presentation = Presentation(BytesIO(data))
    except Exception as exc:
        raise ParseError("corrupt", "pptx 结构无法解析") from exc

    results: list[PageResult] = []
    for index, slide in enumerate(presentation.slides):
        blocks: list[TextBlock | TableBlock] = []
        offset = 0
        for shape in slide.shapes:
            table = getattr(shape, "table", None)
            if table is not None:
                rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
                blocks.append(TableBlock(page_number=index, html=_table_html(rows)))
                continue
            text_frame = getattr(shape, "text_frame", None)
            if text_frame is None:
                continue
            text = text_frame.text.strip()
            if not text:
                continue
            blocks.append(
                TextBlock(
                    page_number=index,
                    page_label=str(index + 1),
                    text=text,
                    char_start=offset,
                    char_end=offset + _utf16_len(text),
                    char_basis="utf16",
                )
            )
            offset += _utf16_len(text) + 1
        results.append(PageResult(page_number=index, blocks=tuple(blocks), engine_id="office-pptx"))
    return results


def parse_xlsx(data: bytes, ctx: EngineContext) -> list[PageResult]:
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ParseError("corrupt", "xlsx 结构无法解析") from exc

    results: list[PageResult] = []
    try:
        for index, sheet in enumerate(workbook.worksheets):
            rows: list[list[str]] = []
            for row in sheet.iter_rows(values_only=True):
                values = ["" if cell is None else str(cell) for cell in row]
                while values and values[-1] == "":
                    values.pop()
                if any(values):
                    rows.append(values)
            blocks: tuple[TableBlock, ...] = ()
            if rows:
                blocks = (
                    TableBlock(
                        page_number=index,
                        page_label=str(index + 1),
                        html=_table_html(rows),
                    ),
                )
            results.append(
                PageResult(page_number=index, blocks=blocks, engine_id="office-xlsx")
            )
    finally:
        workbook.close()
    return results


def _register(name: str, formats: frozenset[str], dependency: str, handler: Any) -> None:
    register(
        PluginSpec(
            name=name,
            formats=formats,
            license_id="MIT",
            dependencies=(dependency,),
            handler=handler,
            egress=(),
            install_hint=f"pip install {dependency}",
        )
    )


_register("office-docx", frozenset({"docx"}), "docx", parse_docx)
_register("office-pptx", frozenset({"pptx"}), "pptx", parse_pptx)
_register("office-xlsx", frozenset({"xlsx"}), "openpyxl", parse_xlsx)
