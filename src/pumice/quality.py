"""出口断言与错误分类（NFR-AVL-7 / NFR-AVL-8）。

出口四件套：非空内容 / 乱码率上限 / 未被截断 / 耗时在预算内。任一不过即
判该次解析失败或降级——判定结果同时喂给指标，避免判定逻辑与指标口径两套
实现漂移（ADR-010 决策 4）。

错误四分类：encrypted / corrupt / unsupported / empty，不允许一律报成
"解析失败"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pumice.errors import DOCUMENT_ERROR_CODES, ParseError
from pumice.schema import ParsedFile, TextBlock

GARBLE_MARKERS = ("(cid:",)
REPLACEMENT_CHAR = "�"

DEFAULT_TIME_BUDGET_S = 120.0

_ERROR_MARKERS = (
    ("encrypted", ("encrypted", "password", "decrypt", "locked", "密码", "加密")),
    ("unsupported", ("unsupported", "not supported", "不支持")),
    ("corrupt", ("corrupt", "damaged", "malformed", "broken", "invalid", "损坏")),
)

# 行首序号：跨页表格被切断时，相邻两页的末行与首行序号应当连续
_ROW_NUMBER = re.compile(r"^\s*(\d{1,6})\b")
# 句末标点：跨页段落被截断时，前一页末行不以它收尾
_SENTENCE_END = "。．.!?！？；;:：,，、)）】」』\"'”’…—"


@dataclass
class QualityReport:
    violations: list[str] = field(default_factory=list)
    garble_ratio: float = 0.0
    truncated: bool = False
    continuity_breaks: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations


def garble_ratio(text: str) -> float:
    """`(cid:` 标记与 U+FFFD 替换字符占输出字符数的比例。"""
    if not text:
        return 0.0
    bad = text.count(REPLACEMENT_CHAR)
    for marker in GARBLE_MARKERS:
        bad += text.count(marker)
    return bad / len(text)


def _page_lines(result: ParsedFile) -> list[tuple[int, list[str]]]:
    """按页归并文本块的行，页号升序。"""
    pages: dict[int, list[str]] = {}
    for block in result.content:
        if isinstance(block, TextBlock):
            pages.setdefault(block.page_number, []).extend(block.text.splitlines())
    return [(page, lines) for page, lines in sorted(pages.items()) if lines]


def detect_continuity_breaks(result: ParsedFile) -> list[str]:
    """跨页连续性断裂的类型清单（NFR-OBS-9）。

    只在相邻页之间判：前一页的末行与后一页的首行是一对边界。

    - `table`：两侧行首序号都存在且连续，说明同一张表被页边界切成两块
    - `paragraph`：前页末行不以句末标点收尾，后页首行又不是新段落的起点
      （不以序号开头），说明段落被页边界截断

    启发式口径，阈值标定依赖基准语料集（NFR §12 待补）。判出即计数，
    不改变解析结果——这是可观测信号，不是出口断言。
    """
    pages = _page_lines(result)
    if len(pages) < 2:
        return []

    breaks: list[str] = []
    for (_, before), (_, after) in zip(pages, pages[1:], strict=False):
        tail, head = before[-1], after[0]
        tail_number = _ROW_NUMBER.match(tail)
        head_number = _ROW_NUMBER.match(head)
        if tail_number and head_number:
            if int(head_number.group(1)) == int(tail_number.group(1)) + 1:
                breaks.append("table")
            continue
        if head_number is None and tail.strip() and tail.rstrip()[-1] not in _SENTENCE_END:
            breaks.append("paragraph")
    return breaks


def check_result(
    result: ParsedFile,
    duration_s: float,
    budget_s: float = DEFAULT_TIME_BUDGET_S,
    garble_ceiling: float = 0.02,
) -> QualityReport:
    report = QualityReport()
    if not result.content:
        report.violations.append("empty_content")

    text = "".join(
        block.text for block in result.content if isinstance(block, TextBlock)
    )
    report.garble_ratio = garble_ratio(text)
    if report.garble_ratio > garble_ceiling:
        report.violations.append("garble_ratio_exceeded")

    report.truncated = result.diagnostics.truncated
    if report.truncated:
        report.violations.append("truncated")

    report.continuity_breaks = detect_continuity_breaks(result)

    if duration_s > budget_s:
        report.violations.append("time_budget_exceeded")
    return report


def classify_error(exc: Exception) -> str:
    """把引擎侧异常收敛到 NFR-AVL-8 的文档四分类。

    宿主类错误（超时、起进程失败、超限）不是文档问题，保留原码。
    """
    if isinstance(exc, ParseError):
        if exc.code in DOCUMENT_ERROR_CODES:
            return exc.code
        if exc.code != "plugin_error":
            return exc.code
        message = exc.message.lower()
    else:
        message = str(exc).lower()

    for code, markers in _ERROR_MARKERS:
        if any(marker in message for marker in markers):
            return code
    return "corrupt"
