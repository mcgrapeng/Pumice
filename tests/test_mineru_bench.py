"""MinerU 路径基准与嵌套块提取的回归。

这轮实测暴露了三个真实 bug，各自一条测试钉住：

1. 表格 HTML 在**嵌套层**（`blocks[].lines[].spans[].html`）——之前的实现只
   看 block 自身的 `html`/`csv`，所有表格都拿不到。
2. `para_blocks` 与 `preproc_blocks` 里是**同一份内容**，不去重会产出两份。
3. `effort=medium` 会丢掉表格内容，必须 `high`。
"""

from __future__ import annotations

import json

from pumice.bench.mineru_bench import MINERU_GOLD, MinerUBenchReport, run
from pumice.plugins.mineru import (
    DEFAULT_EFFORT,
    _block_text,
    _data,
    _iter_lines,
    _iter_spans,
    _page_blocks,
    _table_html,
)


def _nested_table_block() -> dict:
    """实测 3.2.3 兼容层的表格块形状。"""
    return {
        "type": "table",
        "bbox": [77, 108, 257, 169],
        "blocks": [
            {
                "bbox": [77, 108, 257, 169],
                "type": "table_body",
                "angle": 0,
                "lines": [
                    {
                        "bbox": [77, 108, 257, 169],
                        "spans": [
                            {
                                "bbox": [77, 108, 257, 169],
                                "type": "table",
                                "html": (
                                    "<table><tr><td>NAME</td><td>VALUE</td></tr>"
                                    "<tr><td>alpha</td><td>1</td></tr></table>"
                                ),
                            }
                        ],
                        "index": 0,
                    }
                ],
                "index": 0,
            }
        ],
        "index": 0,
    }


def test_table_html_is_found_in_nested_spans():
    """表格 HTML 在 blocks[].lines[].spans[].html——这是实测的常态形状。"""
    html = _table_html(_nested_table_block())
    assert "<table>" in html
    assert "NAME" in html
    assert "alpha" in html


def test_table_html_prefers_span_html_over_block_csv():
    block = _nested_table_block()
    block["csv"] = "WRONG,COLUMN"
    assert "WRONG" not in _table_html(block)


def test_table_html_falls_back_to_block_html():
    assert _table_html({"type": "table", "html": "<table><tr><td>x</td></tr></table>"}) == (
        "<table><tr><td>x</td></tr></table>"
    )


def test_table_html_builds_from_csv_when_nothing_else():
    html = _table_html({"type": "table", "csv": "A,B\n1,2"})
    assert "<th>A</th>" in html
    assert "<td>1</td>" in html


def test_iter_lines_descends_into_nested_blocks():
    lines = _iter_lines(_nested_table_block())
    assert len(lines) == 1


def test_iter_spans_collects_from_nested_lines():
    spans = _iter_spans(_nested_table_block())
    assert len(spans) == 1
    assert "NAME" in spans[0]["html"]


def test_block_text_reads_nested_span_content():
    block = {
        "type": "text",
        "blocks": [
            {
                "type": "text_body",
                "lines": [
                    {"spans": [{"type": "text", "content": "嵌套文本"}]},
                ],
            }
        ],
    }
    assert _block_text(block) == "嵌套文本"


def test_page_blocks_does_not_duplicate_table_from_two_sources():
    """para_blocks 与 preproc_blocks 是同一份内容——表格只能出现一次。"""
    block = _nested_table_block()
    page = {"para_blocks": [block], "preproc_blocks": [block]}
    blocks = _page_blocks(page, 0)
    tables = [b for b in blocks if getattr(b, "type", "") == "table"]
    assert len(tables) == 1


def test_page_blocks_classifies_table_and_text_separately():
    page = {
        "para_blocks": [
            _nested_table_block(),
            {
                "type": "text",
                "lines": [{"spans": [{"type": "text", "content": "段落"}]}],
            },
        ],
        "preproc_blocks": [],
    }
    blocks = _page_blocks(page, 0)
    kinds = [getattr(b, "type", "") for b in blocks]
    assert kinds.count("table") == 1
    assert kinds.count("text") == 1


def test_page_blocks_sets_page_label():
    page = {
        "para_blocks": [
            {
                "type": "text",
                "lines": [{"spans": [{"type": "text", "content": "段落"}]}],
            }
        ],
        "preproc_blocks": [],
    }
    blocks = _page_blocks(page, 2)
    assert blocks[0].page_number == 2
    assert blocks[0].page_label == "3"


def test_default_effort_is_high():
    """effort=medium 实测会丢掉表格内容（pdf_table 只剩 "VALUE"）。"""
    assert DEFAULT_EFFORT == "high"
    assert _data()["effort"] == "high"


def test_mineru_gold_covers_all_pdf_samples():
    from pumice.bench.corpus import build_all

    pdf_names = {s.name for s in build_all() if s.format_id == "pdf"}
    assert pdf_names == set(MINERU_GOLD)


def test_mineru_bench_skips_without_service_url(monkeypatch):
    monkeypatch.delenv("PUMICE_MINERU_URL", raising=False)
    report = run()
    assert report.skipped
    assert report.samples == []


def test_mineru_bench_report_json_shape():
    report = MinerUBenchReport()
    report.samples = []
    payload = report.to_json()
    assert "samples" in payload
    assert "passed" in payload
    assert "decision_summary" in payload
    assert json.dumps(payload)  # 可序列化


def test_mineru_bench_evaluate_pins_mineru_hint(monkeypatch):
    """MinerU 路径的 gold 衡量 MinerU 自身输出：必须传 plugin_hint 锁定引擎。"""
    from pumice.bench.corpus import Sample
    from pumice.bench.mineru_bench import _evaluate
    from pumice.schema import SCHEMA_VERSION, ParsedFile, TextBlock

    seen: dict[str, object] = {}

    class _Outcome:
        pass

    outcome = _Outcome()
    outcome.result = ParsedFile(
        schema_version=SCHEMA_VERSION,
        content=[TextBlock(page_number=0, text="000 ROW-")],
        extra={
            "engine__primary": "mineru",
            "engine__pages": {"0": "mineru"},
        },
    )

    def fake_route(data, format_id, plugin_hint=""):
        seen["format_id"] = format_id
        seen["plugin_hint"] = plugin_hint
        return outcome

    import pumice.router

    monkeypatch.setattr(pumice.router, "route", fake_route)
    sample = Sample(name="unit", format_id="pdf", data=b"", gold={})
    metrics = _evaluate(sample, {"text_contains": ["000 ROW-"], "expect_tables": 0})

    assert seen == {"format_id": "pdf", "plugin_hint": "mineru"}
    assert metrics.ok
    assert metrics.engine_pages == {"0": "mineru"}
