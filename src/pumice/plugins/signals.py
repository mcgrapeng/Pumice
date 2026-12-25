"""引擎能力描述层的受控词表与信号类型（ADR-016 / ADR-017）。

能力是插件的**静态声明**：插件在 `PluginSpec` 里写它擅长什么、代价多大、
能不能按页取子集。词表集中在这里，注册点校验，策略层（ADR-017）消费。

为什么是受控词表而不是自由字符串：能力会被策略表按字面匹配，也会被
`/v1/ready` 与 UI 透出；自由字符串会让「text_layer」和「textLayer」各写
一套，策略静默失效。词表只增不改语义。

`PageSignal` / `DocumentSignals` 是预路由的信号形状：probe 只做轻量分类
（不产出内容块），这里只定义类型，算法在 `pumice.routing`（ADR-017）。
"""

from __future__ import annotations

from dataclasses import dataclass

#: 能力词表。新增值要走 NFR-EXT-4 的兼容流程：只增不改语义。
CAPABILITIES: frozenset[str] = frozenset(
    {
        "text_layer",  # 能从 born-digital 文本层直接取字
        "layout",  # 版面分析（分栏/阅读顺序）
        "table_structure",  # 结构化表格（HTML 主形式）
        "ocr",  # 图像/扫描页文字识别
        "reading_order",  # 跨栏/跨块阅读顺序
        "bbox",  # 块级坐标（0..1 归一化）
        "formula",  # 公式
        "image_region",  # 图片/图表区域
        "native_structure",  # Office 结构直读（ADR-002 Office 约束）
    }
)

#: 代价档位。没有数字：量级来自基准标定，不写死在声明里。
COST_CLASSES: tuple[str, ...] = ("fast", "standard", "heavy")

#: `ctx.pages` 的取页语义：
#: - none：整份处理，忽略 ctx.pages
#: - span：只支持连续区间（如 MinerU 的 start_page_id/end_page_id）
#: - exact：支持任意离散页集合（如 pdf-inspector 的 pages=[...]）
PAGE_SELECT_MODES: tuple[str, ...] = ("none", "span", "exact")


@dataclass(frozen=True)
class PageSignal:
    """一页的预路由信号。全部字段有默认值——缺省即「未知」。"""

    page: int  # 0-based，与 Core Schema 的 page_number 同口径
    needs_ocr: bool = False
    has_table: bool = False
    has_columns: bool = False
    is_complex: bool = False
    blank: bool = False
    reasons: tuple[str, ...] = ()
    confidence: float = 0.0


@dataclass(frozen=True)
class DocumentSignals:
    """一次 probe 的产出。`source` 进决策记录，便于排障归因。"""

    pages: tuple[PageSignal, ...] = ()
    page_count: int | None = None
    source: str = ""


def validate_capability_declaration(
    *,
    name: str,
    capabilities: frozenset[str],
    cost_class: str,
    page_select: str,
) -> None:
    """注册点校验（ADR-016）。不合规抛 ValueError，带上插件名与越界值。"""
    unknown = capabilities - CAPABILITIES
    if unknown:
        raise ValueError(
            f"插件 {name!r} 声明了未知能力 {sorted(unknown)}；"
            f"受控词表见 pumice.plugins.signals.CAPABILITIES"
        )
    if cost_class not in COST_CLASSES:
        raise ValueError(
            f"插件 {name!r} 的 cost_class {cost_class!r} 不在 {COST_CLASSES}"
        )
    if page_select not in PAGE_SELECT_MODES:
        raise ValueError(
            f"插件 {name!r} 的 page_select {page_select!r} 不在 {PAGE_SELECT_MODES}"
        )
