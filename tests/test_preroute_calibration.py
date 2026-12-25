"""预路由探针标定回归（ADR-017 P4）。

两组事实钉在这里，防止探针或路由落点漂回未标定状态：

1. **索引口径一致**：`pdf_inspector.classify_pdf_bytes().pages_needing_ocr`
   是 0 基，`extract_pages_markdown_bytes().pages_needing_ocr` 是 1 基；
   `probe_pdf_inspector` 产出的 `PageSignal.page` 必须 0 基且与 extract 对
   扫描件的逐页 OCR 集合一致。
2. **不一致时走兜底**：`pdf_blank_page` 的第 2 页（0 基页 1）classify 漏报、
   extract 能报——探针只做粗标签，漏报的空白页仍由路由的逐页升档接住
   （`page_escalated`），不会静默丢页。
"""

from __future__ import annotations

from functools import lru_cache

import pdf_inspector as inspector

from pumice.bench.corpus import Sample, build_all, build_perf_samples
from pumice.plugins.base import EngineContext
from pumice.plugins.pdf_inspector import probe_pdf_inspector
from pumice.plugins.registry import load_modules
from pumice.router import route


@lru_cache(maxsize=1)
def _by_name() -> dict[str, Sample]:
    load_modules()
    samples = list(build_all()) + list(build_perf_samples())
    return {sample.name: sample for sample in samples if sample.format_id == "pdf"}


def _extract_ocr_pages(data: bytes) -> set[int]:
    """`extract_pages_markdown_bytes` 的 1 基页号 → 0 基集合。"""
    extraction = inspector.extract_pages_markdown_bytes(data)
    return {int(page) - 1 for page in extraction.pages_needing_ocr}


def test_probe_signals_are_zero_based_and_match_extract_on_scans():
    samples = _by_name()
    scan = samples["perf_scan_10p"]
    probe = probe_pdf_inspector(scan.data, EngineContext(format="pdf"))
    assert probe is not None
    probe_ocr = {signal.page for signal in probe.pages if signal.needs_ocr}
    assert probe_ocr == _extract_ocr_pages(scan.data)
    assert min(probe_ocr) == 0, "PageSignal.page 必须 0 基"
    assert probe.source == "pdf-inspector:classify"


def test_classify_misses_blank_page_but_route_escalates_it():
    """classify 对空白页漏报；路由仍按逐页升档兜底（degraded 标出）。"""
    samples = _by_name()
    blank = samples["pdf_blank_page"]
    probe = probe_pdf_inspector(blank.data, EngineContext(format="pdf"))
    assert probe is not None
    probe_ocr = {signal.page for signal in probe.pages if signal.needs_ocr}
    extract_ocr = _extract_ocr_pages(blank.data)
    assert extract_ocr == {1}, "extract 应能报出 0 基页 1"
    assert probe_ocr == set(), "classify 对该样本不报 OCR 页（已知漏报）"

    outcome = route(blank.data, "pdf")
    assert outcome.result.diagnostics.degraded is True
    assert outcome.result.diagnostics.degraded_reason == "page_escalated"
    assert "page_unfilled:1" in outcome.result.diagnostics.warnings


def test_probe_reports_no_table_or_layout_labels_on_corpus():
    """探针是 classify 级——表格/分栏/空白页标签当前不可达（策略表待更强探针）。"""
    samples = _by_name()
    for name in ("pdf_columns", "pdf_table", "pdf_cross_page_table"):
        probe = probe_pdf_inspector(samples[name].data, EngineContext(format="pdf"))
        assert probe is not None, name
        assert all(not signal.has_table for signal in probe.pages), name
        assert all(not signal.has_columns for signal in probe.pages), name
        assert all(not signal.blank for signal in probe.pages), name
