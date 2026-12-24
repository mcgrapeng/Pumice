"""`mark_truncated` 语义的回归：截断必须结构化上报，不能只留在 warnings 里。

baseline-file-parser-api 的 `mark_truncated(reason)` 说的是「显式标记内容被
截断，不静默丢数据」。落进 Core Schema 就是 `Diagnostics.truncated` /
`truncate_reasons`——消费方据此判断「这份输出不完整」，`truncated_total`
指标也吃 `truncate_reasons[0]`。

修之前这两个字段**全仓无生产者**：`quality.py:183` 读它、`worker.py:325`
打指标，但没有任何插件写过，所以 `truncated` 恒为 False。
"""

from __future__ import annotations

import io

import pytest

from pumice.plugins.base import PageResult
from pumice.quality import check_result
from pumice.router import route
from pumice.schema import Diagnostics, ParsedFile, TextBlock


def _result(truncated: bool, reasons: list[str]) -> ParsedFile:
    return ParsedFile(
        schema_version="1.1.0",
        content=[TextBlock(page_number=0, text="正文")],
        diagnostics=Diagnostics(truncated=truncated, truncate_reasons=reasons),
    )


def test_quality_reports_truncation_as_a_violation():
    """截断要进 quality 的 violations——否则 worker 不会把文档标降级。"""
    report = check_result(_result(True, ["xlsx_table_truncated_shape"]), 0.1, 10.0)
    assert report.truncated is True
    assert "truncated" in report.violations
    assert report.ok is False


def test_quality_is_clean_without_truncation():
    report = check_result(_result(False, []), 0.1, 10.0)
    assert report.truncated is False
    assert "truncated" not in report.violations


def test_router_aggregates_truncate_reasons_from_pages(monkeypatch):
    """插件的截断原因要汇总进 Diagnostics——这是缺的那个生产者。"""
    from pumice.plugins.base import FormatSpec, PluginSpec, Tier
    from pumice.plugins.formats import FORMAT_BY_ID
    from pumice.plugins.registry import PLUGINS

    def fake(data: bytes, ctx) -> list[PageResult]:
        return [
            PageResult(
                page_number=0,
                blocks=(TextBlock(page_number=0, text="一页内容"),),
                engine_id="fake-trunc",
                truncate_reasons=("xlsx_table_truncated_shape",),
            )
        ]

    monkeypatch.setitem(
        PLUGINS,
        "fake-trunc",
        PluginSpec(
            name="fake-trunc",
            formats=frozenset({"xlsx"}),
            license_id="MIT",
            handler=fake,
        ),
    )
    monkeypatch.setitem(
        FORMAT_BY_ID,
        "xlsx",
        FormatSpec(
            "xlsx",
            (".xlsx",),
            ("application/octet-stream",),
            (Tier(plugins=("fake-trunc",)),),
        ),
    )

    outcome = route(b"PK\x03\x04", "xlsx")

    assert outcome.result.diagnostics.truncated is True
    assert "xlsx_table_truncated_shape" in outcome.result.diagnostics.truncate_reasons


def test_router_leaves_truncated_false_when_nothing_was_cut(monkeypatch):
    """没截断的文档不能被误标成截断——那会让告警长期误报。"""
    from pumice.plugins.base import FormatSpec, PluginSpec, Tier
    from pumice.plugins.formats import FORMAT_BY_ID
    from pumice.plugins.registry import PLUGINS

    def fake(data: bytes, ctx) -> list[PageResult]:
        return [
            PageResult(
                page_number=0,
                blocks=(TextBlock(page_number=0, text="完整内容"),),
                engine_id="fake-clean",
            )
        ]

    monkeypatch.setitem(
        PLUGINS,
        "fake-clean",
        PluginSpec(
            name="fake-clean",
            formats=frozenset({"xlsx"}),
            license_id="MIT",
            handler=fake,
        ),
    )
    monkeypatch.setitem(
        FORMAT_BY_ID,
        "xlsx",
        FormatSpec(
            "xlsx",
            (".xlsx",),
            ("application/octet-stream",),
            (Tier(plugins=("fake-clean",)),),
        ),
    )

    outcome = route(b"PK\x03\x04", "xlsx")

    assert outcome.result.diagnostics.truncated is False
    assert outcome.result.diagnostics.truncate_reasons == []


def test_truncate_reasons_are_deduped_and_ordered():
    """多个页报告同一个原因时只留一条，且保序（指标吃 [0]）。"""

    def fake(data: bytes, ctx) -> list[PageResult]:
        return [
            PageResult(
                page_number=0,
                blocks=(TextBlock(page_number=0, text="a"),),
                engine_id="fake",
                truncate_reasons=("first_reason",),
            ),
            PageResult(
                page_number=1,
                blocks=(TextBlock(page_number=1, text="b"),),
                engine_id="fake",
                truncate_reasons=("first_reason", "second_reason"),
            ),
        ]

    from pumice.plugins.base import FormatSpec, PluginSpec, Tier
    from pumice.plugins.formats import FORMAT_BY_ID
    from pumice.plugins.registry import PLUGINS

    mp = pytest.MonkeyPatch()
    try:
        mp.setitem(
            PLUGINS,
            "fake-dup",
            PluginSpec(
                name="fake-dup",
                formats=frozenset({"xlsx"}),
                license_id="MIT",
                handler=fake,
            ),
        )
        mp.setitem(
            FORMAT_BY_ID,
            "xlsx",
            FormatSpec(
                "xlsx",
                (".xlsx",),
                ("application/octet-stream",),
                (Tier(plugins=("fake-dup",)),),
            ),
        )
        outcome = route(b"PK\x03\x04", "xlsx")
    finally:
        mp.undo()

    reasons = outcome.result.diagnostics.truncate_reasons
    assert reasons == ["first_reason", "second_reason"]


def test_pdf_page_limit_truncates_when_option_is_set(monkeypatch):
    """NFR-LIM-2：超页数默认显式失败，`truncatePages` 时降级为前 N 页并 mark_truncated。"""
    from pumice.plugins import pdf_inspector

    monkeypatch.setattr(pdf_inspector, "MAX_PAGES", 2)

    # 3 页 PDF：pdf 生成用 reportlab（品牌依赖已在锁文件里）
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    for index in range(3):
        pdf.drawString(72, 720, f"PAGE-{index}")
        pdf.showPage()
    pdf.save()
    data = buffer.getvalue()

    from pumice.errors import ParseError
    from pumice.plugins.base import EngineContext

    with pytest.raises(ParseError) as excinfo:
        pdf_inspector.parse_pdf_inspector(data, EngineContext(format="pdf"))
    assert excinfo.value.code == "too_large"

    pages = pdf_inspector.parse_pdf_inspector(
        data, EngineContext(format="pdf", options={"truncatePages": True})
    )
    assert pages, "降级路径也要产出前 N 页"
    assert any(page.truncate_reasons for page in pages), "降级必须 mark_truncated"
    reasons = {reason for page in pages for reason in page.truncate_reasons}
    assert any(reason.startswith("pdf_pages_truncated:") for reason in reasons)
