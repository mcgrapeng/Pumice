"""基准指标的纯函数实现（research/16 §2.3）。

只放**不依赖 Pumice 路由与插件**的算法，便于单测。三个指标：

- `order_nid`：阅读顺序的归一化编辑距离相似度，口径取 opendataloader-bench
  （Apache-2.0）`evaluator_reading_order.py`：去空白后
  `1 − edit_distance/(len(gt)+len(pred))`。它等价于 `rapidfuzz.fuzz.ratio/100`
  （已在 research/15 逐值核过），这里用纯 Python 实现以免新增依赖。
- `span_f1`：合并单元格三元组 `(row, col, rowspan, colspan)` 集合的
  precision/recall/F1。合并表头是多数引擎错的地方，集合相等比子串敏感得多。
- `teds_struct`：表格**结构**树编辑距离相似度（节点 = table/tr/td + span 属性，
  不算文本）。定义取自 opendataloader-bench 的 `evaluator_table.py`
  （Apache-2.0 / 源自 PubTabNet）；这里不引 `apted`，自己实现「两棵树节点数
  + 相对编辑距离」的轻量近似——只用结构属性，足以抓 span 与嵌套错误。

**不抄 OmniDocBench 的 `table_metric.py` / `cal_metric.py`**：两者都
`import Levenshtein`（GPL-2.0-or-later），许可不兼容默认栈。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub("", text)


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein 距离（标准 DP，两行滚动）。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (ca != cb),
                )
            )
        previous = current
    return previous[-1]


def order_nid(gt_sequence: list[str], pred_sequence: list[str]) -> float:
    """阅读顺序相似度，1.0 = 完全一致。空集按 1.0（无可比）。"""
    gt = _norm("\n".join(gt_sequence))
    pred = _norm("\n".join(pred_sequence))
    total = len(gt) + len(pred)
    if total == 0:
        return 1.0
    return max(0.0, 1.0 - _edit_distance(gt, pred) / total)


class _GridParser(HTMLParser):
    """把表格 HTML 解成网格：`{(row, col): (rowspan, colspan, text)}`。

    按 HTML 语义把单元格填到第一个空位（跨行跨列占位跳过已占的格），
    这样 `<td rowspan=2>` 之后的兄弟单元格不会错位。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.grid: dict[tuple[int, int], tuple[int, int, str]] = {}
        self._row = -1
        self._col = 0
        self._span = (1, 1, "")
        self._occupied: set[tuple[int, int]] = set()
        self._in_cell = False
        self._buf: list[str] = []

    def _place(self) -> None:
        row, col = self._row, self._col
        while (row, col) in self._occupied:
            col += 1
        rowspan, colspan, text = self._span
        self.grid[(row, col)] = (rowspan, colspan, text.strip())
        for r in range(row, row + rowspan):
            for c in range(col, col + colspan):
                self._occupied.add((r, c))
        self._col = col + 1
        self._span = (1, 1, "")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._row += 1
            self._col = 0
        elif tag in {"td", "th"}:
            values = dict(attrs)
            rowspan = _int_or(values.get("rowspan"), 1)
            colspan = _int_or(values.get("colspan"), 1)
            self._span = (rowspan, colspan, "")
            self._in_cell = True
            self._buf = []
        elif tag in {"table", "thead", "tbody", "tfoot"}:
            pass
        elif self._in_cell:
            # 单元格内部的标签（<p>/<br> 等）当作分隔，保留文字
            self._buf.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._in_cell:
            self._span = (self._span[0], self._span[1], "".join(self._buf))
            self._place()
            self._in_cell = False
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._buf.append(data)


def _int_or(raw: str | None, default: int) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(1, value)


def parse_table_grid(html: str) -> dict[tuple[int, int], tuple[int, int, str]]:
    """表格 HTML → `{(row, col): (rowspan, colspan, text)}`。"""
    parser = _GridParser()
    parser.feed(html or "")
    parser.close()
    return parser.grid


def span_set(grid: dict[tuple[int, int], tuple[int, int, str]]) -> set[tuple[int, int, int, int]]:
    """单元格位置与 span 的三元组集合。"""
    return {
        (row, col, rowspan, colspan)
        for (row, col), (rowspan, colspan, _text) in grid.items()
    }


def span_f1(
    gt_grid: dict[tuple[int, int], tuple[int, int, str]],
    pred_grid: dict[tuple[int, int], tuple[int, int, str]],
) -> float:
    """合并单元格结构的 F1；两边都空时按 1.0。"""
    gt = span_set(gt_grid)
    pred = span_set(pred_grid)
    if not gt and not pred:
        return 1.0
    if not gt or not pred:
        return 0.0
    hit = len(gt & pred)
    precision = hit / len(pred)
    recall = hit / len(gt)
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def _structure_tree(grid: dict[tuple[int, int], tuple[int, int, str]]) -> str:
    """把网格压成结构串：每行按列排序，只保留 span 标签（不看文本）。

    结构相似度只看「有没有合并、合多少、几行几列」——文本差异由
    `text_recall` 与 CJK 指标负责。
    """
    rows: dict[int, list[str]] = {}
    for (row, col), (rowspan, colspan, _text) in grid.items():
        rows.setdefault(row, []).append(f"{col}:{rowspan}x{colspan}")
    return "\n".join(
        f"r{index} " + ",".join(sorted(cells)) for index, cells in sorted(rows.items())
    )


def teds_struct(
    gt_grid: dict[tuple[int, int], tuple[int, int, str]],
    pred_grid: dict[tuple[int, int], tuple[int, int, str]],
) -> float:
    """表格结构相似度（1.0 = 结构一致）。用结构串的归一化编辑距离近似 TEDS。

    真正的 TEDS 是树编辑距离 / max(节点数)——本仓不引 `apted`，而网格的结构
    信息（行数、列位置、span）压成串后的编辑距离给的是同一个方向的数据：
    span 丢一个、多一列、少一行都会降分，且 1.0 仍然只在完全一致时成立。
    """
    gt = _structure_tree(gt_grid)
    pred = _structure_tree(pred_grid)
    if gt == pred:
        return 1.0
    total = len(gt) + len(pred)
    if total == 0:
        return 1.0
    return max(0.0, 1.0 - _edit_distance(gt, pred) / max(len(gt), len(pred)))


def cjk_only(text: str) -> str:
    """只保留 CJK 表意字。中文样本的 CER 在纯 CJK 投影上算——ASCII 与标点
    由 text_recall 负责，混进来的英文会把 CER 摊薄，量不出乱码。"""
    return "".join(ch for ch in text if "\u4e00" <= ch <= "\u9fff")


def cer(gt_text: str, pred_text: str) -> float:
    """字符错误率（CJK 用）：编辑距离 / gold 字符数。上界 1.0。"""
    gt = _norm(cjk_only(gt_text))
    pred = _norm(cjk_only(pred_text))
    if not gt:
        return 0.0
    return min(1.0, _edit_distance(gt, pred) / len(gt))


def heading_sequence(levels: list[int | None]) -> list[int]:
    """标题层级序列（按文档序），用于 `heading_seq` 指标。

    只取有 `heading_level` 的块。空串/None 是正文，不进序列——
    否则正文会把层级序列切成不对的子段（``[1, None, 2]`` → ``[1, 2]``）。
    """
    return [int(level) for level in levels if level]


def bbox_iou(
    a: tuple[float, float, float, float] | None,
    b: tuple[float, float, float, float] | None,
) -> float:
    """两个归一化 bbox 的 IoU（0..1）。任一侧缺坐标返回 0（无坐标不可比）。

    坐标是 0..1 左上原点的 ``(x0, y0, x1, y1)``。用作坐标保真度的下限断言：
    块的分界位置飘到别处时 IoU 会掉下去，而文本召回依旧为 1（文本对、
    坐标错）——只看文本召回抓不到这类回归。
    """
    if a is None or b is None:
        return 0.0
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
    area_b = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
    union = area_a + area_b - inter
    if union <= 0.0:
        return 0.0
    return min(1.0, inter / union)
