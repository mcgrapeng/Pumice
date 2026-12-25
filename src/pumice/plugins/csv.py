"""CSV 插件：产出 `TableBlock` 而不是一串 `TextBlock`。

`.csv` 此前归到 `txt` 格式走 `plain-text`（`formats.py`），按行切块——一行的
逗号分隔值连在一起，消费方拿不到行列结构，RAG 检索时「表头 + 单元格」的对应
关系全丢。

## 编码

复用 `txt._decode`：BOM 声明的编码 + 无 BOM 的 UTF-8，其余一律 `corrupt`。
**不猜**——GBK 与 Big5 的字节域重叠，猜错会静默产出乱码（见 `txt.py` 的
模块 docstring）。

## 配额

`common.table_html` 自带网格与合并区间上限（`MAX_TABLE_GRID_CELLS` /
`MAX_SPAN_CELLS`）；这里再加两道 CSV 特有的闸：

- **字段数**（`MAX_FIELD_COUNT`）：单行字段数。`csv.field_size_limit` 只管
  单个字段长度，管不住「一行一百万个空字段」。
- **行数**（`MAX_ROWS`）：超限就截断并**结构化上报** `truncate_reasons`，
  不是静默丢——`Diagnostics.truncated` 要让消费方看得出「这份输出不完整」。

## 边界

- 首行当表头（`has_header`）：CSV 没有「有没有表头」的元数据，业界惯例是
  首行表头。消费方要区分可以看 `TableBlock.html` 里的 `<th>`。
- 空行跳过；全空文件报 `empty`。
- 引号内的换行由 `csv` 模块自己处理（`"a\nb"` 是一个单元格）。
"""

from __future__ import annotations

import csv
import io
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import table_html
from pumice.plugins.registry import PluginSpec, register
from pumice.plugins.txt import _decode
from pumice.schema import TableBlock

#: 单行字段数上限。CSV 的行宽可以极端离谱（一百万个空字段），`table_html`
#: 的网格闸是按「行 × 列」算的，单这一道挡不住「一行就撑爆」。
MAX_FIELD_COUNT = 1_000

#: 数据行数上限。超限截断并结构化上报。
MAX_ROWS = 100_000

#: 单个字段的字符数上限。`csv.field_size_limit` 默认 131072，按我们的配额
#: 收得更紧——一个 1 MB 的单元格对 RAG 没有意义，只会让表格 HTML 膨胀。
MAX_FIELD_CHARS = 32_768


def parse_csv(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """解析 CSV，产出一个 `TableBlock`。"""
    text = _decode(data)

    csv.field_size_limit(MAX_FIELD_CHARS)
    reader = csv.reader(io.StringIO(text, newline=""))

    rows: list[list[str]] = []
    truncate_reasons: list[str] = []
    for row in reader:
        if not row:
            continue
        if len(row) > MAX_FIELD_COUNT:
            row = row[:MAX_FIELD_COUNT]
            if "csv_row_too_wide" not in truncate_reasons:
                truncate_reasons.append("csv_row_too_wide")
        rows.append(row)
        if len(rows) >= MAX_ROWS:
            if "csv_rows_truncated" not in truncate_reasons:
                truncate_reasons.append("csv_rows_truncated")
            break

    if not rows:
        raise ParseError("empty", "CSV 没有可解析的行")

    html = table_html(rows)
    extra: dict[str, Any] = {
        "pumice__csv__rows": len(rows),
        "pumice__csv__columns": max(len(row) for row in rows),
    }
    return [
        PageResult(
            page_number=0,
            blocks=(
                TableBlock(
                    page_number=0,
                    page_label="1",
                    html=html,
                    content_origin="table",
                ),
            ),
            engine_id="csv",
            truncate_reasons=tuple(truncate_reasons),
            extra=extra,
        )
    ]


register(
    PluginSpec(
        name="csv",
        formats=frozenset({"csv"}),
        license_id="MIT",
        handler=parse_csv,
        egress=(),
        capabilities=frozenset({"table_structure", "text_layer"}),
        cost_class="fast",
        page_select="none",
    )
)
