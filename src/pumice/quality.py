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
from pumice.schema import ParsedFile, TableBlock, TextBlock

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
class PageQuality:
    """单页的结构健康度。

    这不是「解析准确率」——准确率需要人工标注的 gold，线上拿不到。
    这是**结构健康度**：这页有多少乱码、边界处连不连得上。参照
    Docling 的 Confidence Scores 口径（docs/research/12-visualization-and-architecture-benchmark.md
    §5.1），对外只给四档等级，原始分数只进指标与日志。
    """

    page_number: int
    garble_ratio: float = 0.0
    breaks: list[str] = field(default_factory=list)

    @property
    def grade(self) -> str:
        """四档等级：poor / fair / good / excellent。

        阈值照抄 Docling 的 `_score_to_grade`（0.5 / 0.8 / 0.9），但**分数
        的方向要反过来**：Docling 的分数是「置信分」（越大越好），这里算的
        是「健康度」= 1 - 乱码率。

        乱码率的容忍度比「置信分」严得多——3% 的乱码在置信分里还是 good，
        但 3% 的乱码率意味着每 33 个字符就有 1 个是噪声，对 RAG 是实打实
        的污染。所以这里给乱码率单独一档：超过 2% 直接 poor（与 NFR 的
        `garble_ceiling` 同口径），其余按健康度分档。
        """
        if self.garble_ratio > 0.02:
            return "poor"
        score = 1.0 - self.garble_ratio
        if self.breaks:
            # 一次边界断裂就掉到 fair 档以下——断裂是结构问题，比乱码严重。
            score = min(score, 0.49)
        if score < 0.5:
            return "poor"
        if score < 0.8:
            return "fair"
        if score < 0.9:
            return "good"
        return "excellent"


@dataclass
class QualityReport:
    violations: list[str] = field(default_factory=list)
    garble_ratio: float = 0.0
    truncated: bool = False
    continuity_breaks: list[str] = field(default_factory=list)
    pages: list[PageQuality] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations

    @property
    def grade(self) -> str:
        """文档级等级：取最差的一页。

        客户看的是「这份文档整体靠不靠谱」——最差页决定体感。用最低分
        聚合而不是平均：一个 100 页文档里有一页全乱码，平均分仍然很高，
        但那一页的内容进 RAG 就是噪声。
        """
        if not self.pages:
            return "unspecified"
        # 等级顺序必须显式声明——字符串比较是字典序（"excellent" < "poor"），
        # 用 min() 会取反。
        order = ("poor", "fair", "good", "excellent")
        worst = min(order.index(page.grade) for page in self.pages)
        return order[worst]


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
    return [kind for _, kind in _page_breaks(result)]


def _page_breaks(result: ParsedFile) -> list[tuple[int, str]]:
    """逐页边界断裂，带「前页页号」。

    断裂发生在**前页的末尾**，所以归属到前页——这样逐页面板能直接说
    「第 N 页结尾断了」，而不是「第 N 页和第 N+1 页之间断了」还要前端
    自己推断归属。
    """
    pages = _page_lines(result)
    if len(pages) < 2:
        return []

    breaks: list[tuple[int, str]] = []
    for (before_page, before), (_, after) in zip(pages, pages[1:], strict=False):
        tail, head = before[-1], after[0]
        tail_number = _ROW_NUMBER.match(tail)
        head_number = _ROW_NUMBER.match(head)
        if tail_number and head_number:
            if int(head_number.group(1)) == int(tail_number.group(1)) + 1:
                breaks.append((before_page, "table"))
            continue
        if head_number is None and tail.strip() and tail.rstrip()[-1] not in _SENTENCE_END:
            breaks.append((before_page, "paragraph"))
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

    # 逐页健康度：每页的乱码率 + 归属到该页的边界断裂。
    report.pages = _page_qualities(result)

    if duration_s > budget_s:
        report.violations.append("time_budget_exceeded")
    return report


def _page_qualities(result: ParsedFile) -> list[PageQuality]:
    """逐页算结构健康度。

    每页的乱码率独立算——整文档乱码率会被大量正常页稀释，一页全乱码
    在 100 页文档里只占 1%，看不出来。

    表格页也要算进去——只统计文本页会让「整页都是表格」的文档报
    `unspecified`，看起来像没解析过。表格的乱码信号取 HTML 里的替换
    字符与 `(cid:` 标记。
    """
    page_text: dict[int, list[str]] = {}
    for block in result.content:
        if isinstance(block, TextBlock):
            page_text.setdefault(block.page_number, []).append(block.text)
        elif isinstance(block, TableBlock):
            page_text.setdefault(block.page_number, []).append(block.html)

    breaks_by_page: dict[int, list[str]] = {}
    for page_number, kind in _page_breaks(result):
        breaks_by_page.setdefault(page_number, []).append(kind)

    qualities: list[PageQuality] = []
    for page_number in sorted(page_text):
        text = "".join(page_text[page_number])
        qualities.append(
            PageQuality(
                page_number=page_number,
                garble_ratio=garble_ratio(text),
                breaks=breaks_by_page.get(page_number, []),
            )
        )
    return qualities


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
