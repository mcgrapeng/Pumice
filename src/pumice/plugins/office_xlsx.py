"""XLSX 结构直读插件：calamine 快路径 + raw XML 精细层。

- 值、合并区、隐藏 sheet 走 `python-calamine`（MIT，Rust 实现，低内存）；
- 公式/批注/超链接/数字格式/数据验证/条件格式/图表走直接读 OOXML 部件，
  不使用 openpyxl 全量 load（避免幽灵宽 Cell 洪泛，NFR-LIM-4/5）。
"""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import open_zip_safely, precheck_xml_parts, table_html
from pumice.plugins.office_xlsx_xml import (
    MAX_DECLARED_CELLS,
    MAX_SHEET_XML_BYTES,
    chart_summaries,
    enforce_declared_limits,
    parse_sheet_fine,
    part_inventory,
    sheet_parts,
    workbook_defined_names,
    workbook_properties,
)
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TableBlock

MAX_ACTUAL_CELLS = 5_000_000
MAX_SHEETS = 10_000
MAX_HTML_CELLS = 500_000


def _format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _trim_rows(rows: list[list[str]]) -> list[list[str]]:
    while rows and not any(cell != "" for cell in rows[-1]):
        rows.pop()
    width = 0
    for row in rows:
        for index in range(len(row) - 1, -1, -1):
            if row[index] != "":
                width = max(width, index + 1)
                break
    if width == 0:
        return []
    for row in rows:
        if len(row) > width:
            del row[width:]
        elif len(row) < width:
            row.extend([""] * (width - len(row)))
    return rows


def _sheet_rows(
    sheet: Any, warnings: list[str], truncate: list[str] | None = None
) -> tuple[list[list[str]], int]:
    start = sheet.start
    end = sheet.end
    if start is None or end is None:
        return [], 0
    start_row = int(start[0])
    start_col = int(start[1])
    end_row = int(end[0])
    end_col = int(end[1])
    if start_row < 0 or start_col < 0 or end_row < 0 or end_col < 0:
        return [], 0
    # calamine 的行从第 0 行开始返回（含前导空行），列从 start_col 开始；
    # 因此物化网格是 (end_row + 1) × (end_col + 1)，不是只算非空范围。
    projected = (end_row + 1) * (end_col + 1)
    if projected > MAX_ACTUAL_CELLS:
        raise ParseError("too_large", "XLSX 实际读取单元格超出上限")
    # 表格 HTML 的单元格预算（MAX_HTML_CELLS）决定了最终能输出多少行。
    # 提前算出行数上限，读到就停——否则 10 万行 × 20 列的表要先把 200 万个
    # 单元格物化成 Python 字符串再丢掉 75%，那是纯浪费（NFR-PERF-4）。
    max_cols = max(end_col + 1, 1)
    row_budget = max(1, MAX_HTML_CELLS // max_cols)
    rows: list[list[str]] = []
    non_empty = 0
    cells_read = 0
    truncated = False
    for row in sheet.iter_rows():
        if len(rows) >= row_budget:
            truncated = True
            break
        values = [""] * start_col + [_format_cell(v) for v in row]
        cells_read += len(values)
        if cells_read > MAX_ACTUAL_CELLS:
            raise ParseError("too_large", "XLSX 实际读取单元格超出上限")
        non_empty += sum(1 for value in values if value != "")
        rows.append(values)
    if truncated:
        warnings.append("xlsx_table_truncated_shape")
        if truncate is not None:
            truncate.append("xlsx_table_truncated_shape")
    return rows, non_empty


def _merge_spans(
    ranges: list[tuple[tuple[int, int], tuple[int, int]]] | None,
) -> dict[tuple[int, int], tuple[int, int]]:
    spans: dict[tuple[int, int], tuple[int, int]] = {}
    for start, end in ranges or []:
        r1, c1 = int(start[0]), int(start[1])
        r2, c2 = int(end[0]), int(end[1])
        rowspan = max(1, r2 - r1 + 1)
        colspan = max(1, c2 - c1 + 1)
        spans[(r1, c1)] = (rowspan, colspan)
    return spans


def _visible_name(value: Any) -> str:
    name = getattr(value, "name", None)
    if isinstance(name, str) and name:
        return name
    text = str(value)
    return text.rsplit(".", 1)[-1]


def parse_xlsx(data: bytes, ctx: EngineContext) -> list[PageResult]:
    from python_calamine import CalamineWorkbook

    archive = open_zip_safely(data)
    try:
        soft_skipped = precheck_xml_parts(
            archive, ("xl/", "docProps/"), soft_limit_bytes=MAX_SHEET_XML_BYTES
        )
        parts_by_name = sheet_parts(archive)
        enforce_declared_limits(archive, parts_by_name)
        try:
            workbook = CalamineWorkbook.from_filelike(BytesIO(data))
        except Exception as exc:  # noqa: BLE001 - 工作簿损坏统一收敛
            raise ParseError("corrupt", "xlsx 结构无法解析") from exc
        try:
            # 其余读取在工作簿存活期间完成
            result = _read_workbook(
                workbook,
                archive,
                parts_by_name,
                ctx,
                soft_skipped,
            )
        finally:
            try:
                workbook.close()
            except Exception:  # noqa: BLE001 - close 失败不影响已产出的结果
                pass
        _apply_xlsx_render_locations(data, result, ctx)
        return result
    finally:
        archive.close()


def _read_workbook(
    workbook: Any,
    archive: Any,
    parts_by_name: dict[str, str],
    ctx: EngineContext,
    soft_skipped: list[str] = (),
) -> list[PageResult]:
    metadata = list(workbook.sheets_metadata)
    if len(metadata) > MAX_SHEETS:
        raise ParseError("too_large", "XLSX 工作表数量超出上限")
    visible_names = workbook.sheet_names

    targets = ctx.pages
    warnings: list[str] = [f"xlsx_part_xml_oversize:{part}" for part in soft_skipped]
    truncate_reasons: list[str] = []
    results: list[PageResult] = []
    sheet_meta: list[dict[str, Any]] = []
    for index, meta in enumerate(metadata):
        if targets is not None and index not in targets:
            continue
        name = str(meta.name)
        visibility = _visible_name(meta.visible)
        typ = _visible_name(meta.typ)
        hidden = visibility != "Visible"
        if hidden:
            warnings.append(f"xlsx_hidden_sheet:{name}")
        try:
            sheet = workbook.get_sheet_by_index(index)
            rows, non_empty = _sheet_rows(sheet, warnings, truncate_reasons)
            rows = _trim_rows(rows)
            spans = _merge_spans(list(sheet.merged_cell_ranges or []))
        except ParseError:
            raise
        except Exception:  # noqa: BLE001 - 单表失败不拖垮整本工作簿
            warnings.append(f"xlsx_sheet_failed:{name}")
            rows, spans, non_empty = [], {}, 0
        blocks: tuple[TableBlock, ...] = ()
        if rows:
            blocks = (
                TableBlock(
                    page_number=index,
                    page_label=name,
                    html=table_html(rows, spans),
                ),
            )
        part = parts_by_name.get(name)
        fine: dict[str, Any] = {}
        if part is not None:
            try:
                fine = parse_sheet_fine(archive, part, warnings)
            except ParseError:
                raise
            except Exception:  # noqa: BLE001 - 精细层是增量，失败留痕不阻断
                warnings.append(f"xlsx_fine_failed:{name}")
        if fine:
            if fine.get("formulas_truncated"):
                warnings.append(f"xlsx_formulas_truncated:{name}")
                truncate_reasons.append(f"xlsx_formulas_truncated:{name}")
            if fine.get("hyperlinks_truncated"):
                warnings.append(f"xlsx_hyperlinks_truncated:{name}")
                truncate_reasons.append(f"xlsx_hyperlinks_truncated:{name}")
            fine["name"] = name
            fine.pop("formulas_truncated", None)
            fine.pop("hyperlinks_truncated", None)
        sheet_meta.append(
            {
                "index": index,
                "name": name,
                "visible": visibility,
                "type": typ,
                "hidden": hidden,
                "rows": len(rows),
                "non_empty_cells": non_empty,
            }
        )
        if fine:
            sheet_meta[-1]["fine"] = fine
        results.append(
            PageResult(
                page_number=index,
                blocks=blocks,
                engine_id="office-xlsx",
                warnings=(),
                extra={},
            )
        )
    defined_names = workbook_defined_names(archive)
    properties = workbook_properties(archive)
    chart_warnings: list[str] = []
    charts = chart_summaries(archive, chart_warnings)
    warnings.extend(chart_warnings)
    if "xlsx_chart_points_truncated" in chart_warnings:
        truncate_reasons.append("xlsx_chart_points_truncated")
    inventory = part_inventory(archive)
    if results:
        first = results[0]
        meta_extra: dict[str, Any] = {
            "pumice__sheets": sheet_meta,
            "engine__xlsx": {
                "sheet_count": len(metadata),
                "sheet_names": visible_names,
                "properties": properties,
                "defined_names": defined_names,
                "charts": charts,
                "inventory": inventory,
            },
        }
        if warnings:
            meta_extra["engine__xlsx_warnings"] = warnings
        results[0] = PageResult(
            page_number=first.page_number,
            blocks=first.blocks,
            engine_id=first.engine_id,
            warnings=tuple(warnings),
            extra=meta_extra,
            truncate_reasons=tuple(dict.fromkeys(truncate_reasons)),
        )
    return results


def _apply_xlsx_render_locations(
    data: bytes,
    results: list[PageResult],
    ctx: EngineContext,
) -> None:
    """给 XLSX 的表格块补渲染坐标。

    XLSX 的结构单元是**表格**（TableBlock），不是段落——渲染后是一个
    矩形区域，定位方式与 DOCX 的逐词匹配不同：取表格里**所有单元格文字**
    在渲染页上的并集框。

    多个 sheet 会渲染成多页，sheet 顺序与渲染页顺序一致。
    """
    options = getattr(ctx, "options", None) or {}
    if not options.get("renderLocate"):
        return

    from pumice.plugins.render_locate import locate_tables
    from pumice.plugins.soffice import convert_to_pdf

    try:
        rendered = convert_to_pdf(data, ctx)
    except Exception:  # noqa: BLE001 - 渲染失败不该让解析失败
        return

    located = locate_tables(results, rendered)
    if not located:
        return
    for sheet_index, (page_number, bbox) in located.items():
        blocks = list(results[sheet_index].blocks)
        for block_index, block in enumerate(blocks):
            if getattr(block, "type", "") != "table":
                continue
            blocks[block_index] = block.model_copy(
                update={"bbox": bbox, "page_number": page_number}
            )
            break
        # 用 replace 而不是重建：重建会丢掉 truncate_reasons/extra 等既有字段。
        results[sheet_index] = replace(results[sheet_index], blocks=tuple(blocks))


register(
    PluginSpec(
        name="office-xlsx",
        formats=frozenset({"xlsx"}),
        license_id="MIT",
        dependencies=("python_calamine", "lxml"),
        handler=parse_xlsx,
        egress=(),
        install_hint="pip install python-calamine",
        resource_limits={
            "max_declared_cells": MAX_DECLARED_CELLS,
            "max_actual_cells": MAX_ACTUAL_CELLS,
            "max_sheets": MAX_SHEETS,
        },
        capabilities=frozenset({"native_structure", "table_structure"}),
        cost_class="fast",
        page_select="exact",
    )
)
