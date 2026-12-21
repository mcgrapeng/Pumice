"""扫描件 OCR 基准与告警采集的回归测试。

这两个是「基准本身要诚实」的守卫：
- 扫描件样本必须真的没有文本层，否则测的不是 OCR 路径；
- 告警必须进报告，否则被截断的耗时数字会骗人。
"""

from __future__ import annotations

import io
from typing import Any

import pytest

from pumice.bench.corpus import PERF_SCAN_PAGES, _perf_scan_sample
from pumice.bench.perf import _collect_warnings, check_gate


def test_scan_sample_has_no_text_layer() -> None:
    """扫描件样本必须只有像素、没有文本层 —— 否则快路径就取到文字了。"""
    pdfplumber = pytest.importorskip("pdfplumber")
    sample = _perf_scan_sample()[0]
    assert sample.name == "perf_scan_10p"
    assert sample.format_id == "pdf"
    with pdfplumber.open(io.BytesIO(sample.data)) as pdf:
        assert len(pdf.pages) == PERF_SCAN_PAGES
        for page in pdf.pages:
            assert not (page.extract_text() or "").strip()


def test_scan_sample_is_registered_as_ocr_required() -> None:
    """样本的 gold 要标出它需要 OCR，基准才能据此解读结果。"""
    sample = _perf_scan_sample()[0]
    assert sample.gold["ocr_required"] is True
    assert sample.gold["min_pages"] == PERF_SCAN_PAGES


class _Diagnostics:
    def __init__(self, **kwargs: Any) -> None:
        self.warnings = kwargs.get("warnings", [])
        self.truncated = kwargs.get("truncated", False)
        self.truncate_reasons = kwargs.get("truncate_reasons", [])


class _Result:
    def __init__(self, diagnostics: Any) -> None:
        self.diagnostics = diagnostics


class _Outcome:
    def __init__(self, diagnostics: Any) -> None:
        self.result = _Result(diagnostics)


def test_collect_warnings_reads_diagnostics() -> None:
    outcome = _Outcome(_Diagnostics(warnings=["xlsx_table_truncated_shape"]))
    assert _collect_warnings(outcome) == ["xlsx_table_truncated_shape"]


def test_collect_warnings_marks_truncation() -> None:
    outcome = _Outcome(_Diagnostics(truncated=True, truncate_reasons=["shape"]))
    assert _collect_warnings(outcome) == ["truncated:shape"]


def test_collect_warnings_tolerates_missing_diagnostics() -> None:
    class _Bare:
        result = None

    assert _collect_warnings(_Bare()) == []


def test_gate_fails_on_blocked_warning() -> None:
    """截断告警必须让门禁失败 —— 只处理了一部分数据的耗时不算达标。"""
    from pumice.bench.perf import PerfReport, PerfSample

    sample = PerfSample(
        name="perf_xlsx_100kx20",
        format_id="xlsx",
        p95_ms=1000.0,
        warnings=["xlsx_table_truncated_shape"],
    )
    report = PerfReport(samples=[sample])
    thresholds = {
        "samples": {
            "perf_xlsx_100kx20": {
                "p95_ms": 30000,
                "fail_on_warnings": ["xlsx_table_truncated_shape"],
            }
        }
    }
    passed, problems = check_gate(report, thresholds)
    assert not passed
    assert any("xlsx_table_truncated_shape" in item for item in problems)


def test_gate_passes_without_blocked_warning() -> None:
    from pumice.bench.perf import PerfReport, PerfSample

    sample = PerfSample(
        name="perf_xlsx_100kx20",
        format_id="xlsx",
        p95_ms=1000.0,
        warnings=["xlsx_sheet_xml_too_large:xl/worksheets/sheet1.xml"],
    )
    report = PerfReport(samples=[sample])
    thresholds = {
        "samples": {
            "perf_xlsx_100kx20": {
                "p95_ms": 30000,
                "fail_on_warnings": ["xlsx_table_truncated_shape"],
            }
        }
    }
    passed, _ = check_gate(report, thresholds)
    assert passed
