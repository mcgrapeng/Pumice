"""`.xls` / `.ods` 结构直读插件：calamine 读值，不启 LibreOffice。

## 为什么单独一个插件

`.xls`（BIFF8，OLE2 复合文档）与 `.ods`（ODF，ZIP）此前走 `_RENDER` 档：LibreOffice
转 PDF 再抽文本层。**表格结构全丢**——渲染成 PDF 后单元格边界没了，`TableBlock`
产不出来，消费方拿到的只是页面上的一堆文字。

`python-calamine`（MIT，Rust 实现）本身支持 `xlsx` / `xls` / `ods` 三种读法
（实测：真 `.xls` 样本的 sheet 名、值、隐藏态、合并区都能读到）。`office_xlsx`
深度绑定了 OOXML 的 ZIP 结构（`open_zip_safely` / `sheet_parts` /
`enforce_declared_limits`），`.xls` 不是 ZIP 走不了那条路，所以这里单独一个插件
共用它的行/合并区配额闸。

## 没有精细层

`office_xlsx` 的精细层（公式、批注、超链接、数字格式、条件格式、图表缓存）
靠直接读 OOXML 部件。`.xls` 的 BIFF 记录与 `.ods` 的 ODF XML 是两套完全不同的
结构，各写一遍精细层不划算——**这里只出值与合并区**，`extra` 里如实标注
「无精细层」，消费方按 `capabilities` 就能分辨。

## 加密

`.xls` 的加密在 BIFF 里（`FILEPASS` 记录），`python-calamine` 读到就抛错——
收敛成 `encrypted`，不猜口令（NFR-AVL-8）。`.ods` 的加密是 ZIP 里带
`META-INF/manifest.xml` 的加密条目，calamine 同样读不了。
"""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import table_html
from pumice.plugins.office_xlsx import (
    MAX_SHEETS,
    _merge_spans,
    _sheet_rows,
    _trim_rows,
    _visible_name,
)
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TableBlock


def parse_legacy_sheet(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """读 `.xls` / `.ods`，每张工作表产一个 `TableBlock`。"""
    from python_calamine import CalamineWorkbook

    try:
        workbook = CalamineWorkbook.from_filelike(BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - 损坏/加密/格式不符统一收敛
        message = str(exc).lower()
        if "password" in message or "encrypt" in message:
            raise ParseError("encrypted", "表格已加密，需要口令") from exc
        raise ParseError("corrupt", "表格结构无法解析") from exc

    try:
        metadata = list(workbook.sheets_metadata)
        if len(metadata) > MAX_SHEETS:
            raise ParseError("too_large", "工作表数量超出上限")
        names = workbook.sheet_names
        targets = ctx.pages
        warnings: list[str] = []
        truncate_reasons: list[str] = []
        results: list[PageResult] = []
        sheet_meta: list[dict[str, Any]] = []
        for index, meta in enumerate(metadata):
            if targets is not None and index not in targets:
                continue
            name = str(meta.name)
            visibility = _visible_name(meta.visible)
            if visibility != "Visible":
                warnings.append(f"legacy_sheet_hidden:{name}")
            try:
                sheet = workbook.get_sheet_by_index(index)
                rows, non_empty = _sheet_rows(sheet, warnings, truncate_reasons)
                rows = _trim_rows(rows)
                spans = _merge_spans(list(sheet.merged_cell_ranges or []))
            except ParseError:
                raise
            except Exception:  # noqa: BLE001 - 单表失败不拖垮整本工作簿
                warnings.append(f"legacy_sheet_failed:{name}")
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
            sheet_meta.append(
                {
                    "name": name,
                    "visible": visibility,
                    "rows": len(rows),
                    "non_empty_cells": non_empty,
                }
            )
            results.append(
                PageResult(
                    page_number=index,
                    blocks=blocks,
                    engine_id="office-legacy-sheet",
                    warnings=tuple(warnings),
                    extra={},
                )
            )
            warnings = []
    finally:
        try:
            workbook.close()
        except Exception:  # noqa: BLE001 - close 失败不影响已产出的结果
            pass

    if not results:
        raise ParseError("empty", "表格里没有任何可解析的工作表")
    # 工作簿级信息挂第 0 页（路由会把页级 extra 合并到文档级）。
    results[0] = replace(
        results[0],
        extra={
            "pumice__sheets": sheet_meta,
            "engine__legacy_sheet": {
                "sheet_count": len(metadata),
                "sheet_names": [str(n) for n in names],
                # 如实标注：没有公式/批注/超链接/数字格式的精细层。
                "fine_layer": False,
            },
        },
        truncate_reasons=tuple(dict.fromkeys(truncate_reasons)),
    )
    return results


register(
    PluginSpec(
        name="office-legacy-sheet",
        formats=frozenset({"xls", "ods"}),
        license_id="MIT",
        dependencies=("python_calamine",),
        handler=parse_legacy_sheet,
        egress=(),
        install_hint="pip install python-calamine",
        capabilities=frozenset({"native_structure", "table_structure"}),
        cost_class="fast",
        page_select="exact",
    )
)
