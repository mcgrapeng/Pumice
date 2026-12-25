"""页信号 → 页标签（ADR-017）。

把 probe 给出的 `PageSignal` 派生为策略表可匹配的标签；派生规则集中在
这里，阈值只改一处。标签是预路由层的词表，与能力词表（`plugins.signals`）
分开——一边描述「这页是什么」，一边描述「引擎擅长什么」。

索引口径：`PageSignal.page` 一律 0 基（与 Core Schema 的 `page_number`
一致）。各引擎的原始索引可能不同（实测 `pdf_inspector.classify_pdf_bytes`
的 `pages_needing_ocr` 是 0 基、`PagesExtractionResult.pages_needing_ocr`
文档写 1 基），适配器负责转换，`normalize_signals(one_based=True)` 提供
统一入口。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from pumice.plugins.signals import DocumentSignals, PageSignal

#: 标签词表。新增值要同步策略表与测试。
PAGE_LABELS: frozenset[str] = frozenset({"ocr", "table", "layout", "blank", "text"})


def derive_labels(signal: PageSignal) -> tuple[str, ...]:
    """一页信号 → 有序标签（确定性）。

    多特征并存的顺序固定为 ocr → table → layout → blank；没有任何特征
    命中时回到 `("text",)`。策略按 `when ⊆ labels` 匹配，规则表顺序决定
    优先级。
    """
    labels: list[str] = []
    if signal.needs_ocr:
        labels.append("ocr")
    if signal.has_table:
        labels.append("table")
    if signal.has_columns or signal.is_complex:
        labels.append("layout")
    if signal.blank:
        labels.append("blank")
    if not labels:
        return ("text",)
    return tuple(labels)


def normalize_signals(
    signals: DocumentSignals, *, one_based: bool = False
) -> tuple[PageSignal, ...]:
    """把信号归一成按页号排序的 0 基元组。

    `one_based=True` 表示输入页号从 1 起（如 `PagesExtractionResult` 的
    口径），统一减一。非法（负数）页号丢弃；同页重复时后者覆盖前者。
    """
    by_page: dict[int, PageSignal] = {}
    for signal in signals.pages:
        page = int(signal.page) - 1 if one_based else int(signal.page)
        if page < 0:
            continue
        by_page[page] = replace(signal, page=page)
    return tuple(by_page[page] for page in sorted(by_page))


def pages_of(pages: Iterable[int]) -> tuple[int, ...]:
    """去重排序后的页号元组（小工具，避免各调用方各写一份）。"""
    return tuple(sorted({int(page) for page in pages}))
