"""基准设施回归：语料可生成、指标口径正确、门槛能拦住回退（UG-12）。"""

from __future__ import annotations

import json

import pytest

from pumice.bench import runner
from pumice.bench.corpus import SAMPLES, build_all, write_corpus, write_gold
from pumice.bench.runner import Sample, check, evaluate_sample, run
from pumice.plugins.registry import load_modules
from pumice.schema import SCHEMA_VERSION, ParsedFile, TableBlock, TextBlock


@pytest.fixture(autouse=True)
def _loaded():
    load_modules()


def test_corpus_builds_every_declared_sample():
    samples = build_all()
    names = {sample.name for sample in samples}
    assert names == set(SAMPLES)


def test_corpus_parses_to_identical_results_across_builds():
    """解析结果必须可复现。

    字节级做不到：PDF 与 OOXML 都把生成时间写进元数据（reportlab 的
    CreationDate、ZIP 的成员时间戳）。基准要的是「同一份语料每次解析
    出同样的内容」，那才是新旧实现可比的前提。
    """
    from pumice.router import route

    def digest(samples) -> dict[str, str]:
        out: dict[str, str] = {}
        for sample in samples:
            result = route(sample.data, sample.format_id).result
            out[sample.name] = json.dumps(
                [
                    {
                        "type": block.type,
                        "text": getattr(block, "text", None),
                        "html": getattr(block, "html", None),
                        "page": block.page_number,
                    }
                    for block in result.content
                ],
                ensure_ascii=False,
                sort_keys=True,
            )
        return out

    assert digest(build_all()) == digest(build_all())


def test_corpus_writes_files_and_gold_manifest(tmp_path):
    written = write_corpus(tmp_path)
    gold_path = write_gold(tmp_path)
    assert len(written) == len(SAMPLES)
    assert all(path.exists() and path.stat().st_size > 0 for path in written)
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    assert set(gold) == set(SAMPLES)


def test_every_sample_passes_its_gold_expectations():
    report = run()
    failures = {
        sample.name: sample.failures for sample in report.samples if not sample.ok
    }
    assert failures == {}, f"基准样本未达标：{failures}"


def test_metrics_count_table_cells_as_text(monkeypatch):
    """表格里的文字必须计入文本召回，否则表格正确的样本会被误判为失败。"""
    sample = Sample(
        name="unit",
        format_id="docx",
        data=b"",
        gold={"text_contains": ["单元格文字"], "expect_tables": 1},
    )
    result = ParsedFile(
        schema_version=SCHEMA_VERSION,
        content=[
            TextBlock(page_number=0, text="段落", char_start=0, char_end=2, char_basis="page_text"),
            TableBlock(page_number=0, html="<table><tr><td>单元格文字</td></tr></table>"),
        ],
    )

    class _Outcome:
        pass

    outcome = _Outcome()
    outcome.result = result
    monkeypatch.setattr(runner, "route", lambda *a, **k: outcome)
    metrics = evaluate_sample(sample)
    assert metrics.text_recall == 1.0
    assert metrics.actual_tables == 1
    assert metrics.ok


def test_gate_rejects_text_recall_below_threshold():
    report = run()
    assert check(report, {"min_text_recall": 1.0}) == []
    problems = check(report, {"min_text_recall": 1.01})
    assert problems
    assert any("text_recall" in problem for problem in problems)


def test_thresholds_accept_str_and_path(tmp_path):
    """CLI 传进来的是字符串路径，load_thresholds 必须两种都收。"""
    from pumice.bench.runner import load_thresholds

    path = tmp_path / "thresholds.json"
    path.write_text(json.dumps({"min_text_recall": 0.5}), encoding="utf-8")
    assert load_thresholds(path)["min_text_recall"] == 0.5
    assert load_thresholds(str(path))["min_text_recall"] == 0.5


def test_gate_reports_per_sample_failures():
    report = run()
    report.samples[0].ok = False
    report.samples[0].failures = ["missing_text:X"]
    report.formats["pdf"].failures = ["broken:missing_text:X"]
    problems = check(report, {"min_text_recall": 0.0})
    assert any("missing_text:X" in problem for problem in problems)


# --- research/16 §四 A 的指标与门禁 --------------------------------


def test_every_sample_declares_the_new_metrics_when_expected():
    """gold 漂移守卫：样本声称的能力必须有对应 gold 字段。

    语料 docstring 说覆盖什么、gold 就声明什么；否则「声称测了、其实没测」
    会一直漂移下去（research/16 §2.2 记录了三处漂移）。
    """
    samples = {sample.name: sample for sample in build_all()}

    # 多栏样本必须有阅读顺序 gold
    assert "order" in samples["pdf_columns"].gold
    # 每张已知结构的表都要有结构 gold（合并表头是回归最敏感处）
    for name in (
        "pdf_table",
        "docx_merged_table",
        "pptx_group_and_table",
        "xlsx_merged",
        "markdown_structure",
    ):
        assert "table_structure" in samples[name].gold, name
    # 中文样本必须有 CJK gold
    assert "cjk_text" in samples["markdown_structure"].gold


def test_metrics_module_is_pure_and_matches_the_defined_formulas():
    from pumice.bench.metrics import cer, order_nid, parse_table_grid, span_f1, teds_struct

    assert order_nid(["a", "b", "c"], ["a", "b", "c"]) == 1.0
    assert order_nid(["a", "b"], ["b", "a"]) < 0.6
    assert order_nid([], []) == 1.0

    grid = (
        '<table><tr><td colspan="2">头</td></tr>'
        "<tr><td>A</td><td>B</td></tr></table>"
    )
    parsed = parse_table_grid(grid)
    assert parsed[(0, 0)][1] == 2  # colspan
    assert span_f1(parsed, parsed) == 1.0
    assert teds_struct(parsed, parsed) == 1.0

    flat = '<table><tr><td>头</td><td>头</td></tr><tr><td>A</td><td>B</td></tr></table>'
    assert span_f1(parsed, parse_table_grid(flat)) < 1.0
    assert teds_struct(parsed, parse_table_grid(flat)) < 1.0

    assert cer("中文测试", "中文测试") == 0.0
    assert 0 < cer("中文测试", "中文测式") < 0.5


def test_gate_reads_the_new_threshold_keys():
    """`check` 必须真的读 order/span/teds/cer 的阈值——不能只算不判。"""
    report = run()
    report.formats["docx"].cer = 0.5
    problems = check(
        report,
        {
            "min_text_recall": 1.0,
            "per_format": {
                "pdf": {"min_text_recall": 1.0, "min_order_nid": 1.01},
                "docx": {"min_text_recall": 1.0, "min_span_f1": 1.01, "max_cer": 0.02},
                "pptx": {"min_text_recall": 1.0, "min_teds_struct": 1.01},
                "markdown": {"min_text_recall": 1.0},
            },
        },
    )
    assert any("order_nid" in problem for problem in problems), problems
    assert any("span_f1" in problem for problem in problems), problems
    assert any("teds_struct" in problem for problem in problems), problems
    assert any("cer" in problem for problem in problems), problems


def test_table_recall_participates_in_the_gate():
    """`table_recall` 以前只算不判（research/16 §2.2）——现在要能拦住。"""
    report = run()
    assert report.formats["docx"].table_recall == 1.0
    report.formats["docx"].table_recall = 0.5
    problems = check(
        report,
        {
            "min_text_recall": 1.0,
            "per_format": {"docx": {"min_text_recall": 1.0, "min_table_recall": 1.0}},
        },
    )
    assert any("table_recall" in problem for problem in problems), problems


def test_thresholds_file_covers_every_format_in_the_corpus():
    """五档齐备：少配一档就没有门禁（markdown 之前就是缺的）。"""
    from pumice.bench.corpus import build_all as _build

    formats = {sample.format_id for sample in _build()}
    thresholds = runner.load_thresholds()
    assert set(thresholds["per_format"]) >= formats


def test_columns_sample_is_really_detected_as_two_columns():
    """多栏样本要真的被栏检测认出来，否则 order gold 量的是退化结果。"""
    import pdf_inspector as inspector

    sample = {s.name: s for s in build_all()}["pdf_columns"]
    extraction = inspector.extract_pages_markdown_bytes(sample.data)
    assert extraction.pages_with_columns, "多栏样本没被栏检测识别"


def test_order_gold_is_scoped_to_the_engines_it_was_measured_on(monkeypatch):
    """顺序 gold 只在声明的引擎上判定（换引擎后它不是 Pumice 的能力承诺）。

    Pumice 自己不重排阅读顺序——多栏顺序是 pdf-inspector 的栏检测给的。
    `pdf_columns` 的 `order` gold 因此只在 `order_engines` 里声明的主引擎上
    参与判定；换 MinerU / pdf-text 时只记不判，否则 benchmark 会把「引擎
    能力差」当成「Pumice 回归」（research/16 §2.4-5）。
    """
    sample = {s.name: s for s in build_all()}["pdf_columns"]
    assert sample.gold.get("order_engines"), "多栏样本必须声明适用引擎"

    # 故意给交错顺序的产出：对声明的引擎就是回归，对换掉的引擎不应拦门禁
    interleaved = " ".join(
        anchor
        for pair in zip(sample.gold["order"][:20], sample.gold["order"][20:])
        for anchor in pair
    )

    for engine, should_gate in (("pdf-inspector", True), ("mineru", False)):
        class _Outcome:
            pass

        outcome = _Outcome()
        outcome.result = ParsedFile(
            schema_version=SCHEMA_VERSION,
            content=[TextBlock(page_number=0, text=interleaved)],
            extra={"engine__primary": engine},
        )
        monkeypatch.setattr(runner, "route", lambda *a, **k: outcome)
        metrics = evaluate_sample(sample)

        assert metrics.order_engine == engine
        if should_gate:
            assert metrics.order_nid is not None and metrics.order_nid < 1.0
            assert any(failure.startswith("order_nid") for failure in metrics.failures)
            assert not metrics.ok
        else:
            assert metrics.order_nid is None
            assert metrics.order_note == f"engine_out_of_scope:{engine}"
            assert not any(failure.startswith("order_nid") for failure in metrics.failures)


def test_heading_seq_gold_catches_wrong_levels():
    """标题层级序列：文本召回为 1 也要能抓到「层级错」的回归。"""
    from pumice.bench.metrics import heading_sequence

    assert heading_sequence([1, None, 2]) == [1, 2]
    assert heading_sequence([None, None]) == []

    samples = {s.name: s for s in build_all()}
    assert samples["markdown_structure"].gold["heading_seq"] == [1, 2]
    assert samples["pptx_notes_hidden"].gold["heading_seq"] == [1, 1]


def test_content_origin_gold_exists_for_non_body_blocks():
    """非 body 来源（表格/列表/备注）必须进 gold——错标成 body 就是错数据。"""
    samples = {s.name: s for s in build_all()}
    markdown = samples["markdown_structure"].gold["content_origin_expected"]
    assert markdown["列表项甲"] == "list"
    assert markdown["列甲"] == "table"
    assert samples["pptx_notes_hidden"].gold["content_origin_expected"]["SPEAKER-NOTE"] == "notes"


def test_page_label_sample_uses_document_page_labels_not_page_order():
    """页标签 gold 断言的是 /PageLabels（罗马数字 → 小数重排），不是页序。

    恒 `str(page_number + 1)` 的实现在这条 gold 上必然失败——而文本召回仍会是 1。
    """
    samples = {s.name: s for s in build_all()}
    gold = samples["pdf_page_labels"].gold
    labels = gold["page_label_expected"]
    assert labels["PAGE-LABEL-1"] == "i"
    assert labels["PAGE-LABEL-4"] == "iv"
    assert labels["PAGE-LABEL-5"] == "1"
    assert labels["PAGE-LABEL-6"] == "2"

    metrics = evaluate_sample(samples["pdf_page_labels"])
    assert metrics.ok, metrics.failures


def test_page_label_gold_fails_when_label_is_page_order(monkeypatch):
    """把 page_label 换成页序（旧行为）→ gold 必须报 failure。"""
    sample = Sample(
        name="unit",
        format_id="pdf",
        data=b"",
        gold={"page_label_expected": {"PAGE-LABEL-1": "i"}},
    )
    result = ParsedFile(
        schema_version=SCHEMA_VERSION,
        content=[
            TextBlock(page_number=0, page_label="1", text="PAGE-LABEL-1"),
        ],
    )

    class _Outcome:
        pass

    outcome = _Outcome()
    outcome.result = result
    monkeypatch.setattr(runner, "route", lambda *a, **k: outcome)
    metrics = evaluate_sample(sample)

    assert not metrics.ok
    assert any(f.startswith("page_label:PAGE-LABEL-1") for f in metrics.failures)


def test_bbox_iou_metric_bounds():
    from pumice.bench.metrics import bbox_iou

    same = (0.1, 0.2, 0.5, 0.6)
    assert bbox_iou(same, same) == 1.0
    assert bbox_iou(same, (0.2, 0.3, 0.5, 0.6)) < 1.0
    disjoint = (0.7, 0.7, 0.9, 0.9)
    assert bbox_iou(same, disjoint) == 0.0
    # 缺坐标不可比：返回 0 而不是崩（不是「坐标对」）
    assert bbox_iou(same, None) == 0.0
    assert bbox_iou(None, same) == 0.0


def test_bbox_gold_is_measured_on_the_pdf_table():
    """坐标保真度要有真数字（不是 None）——这是文本召回抓不到的那类回归。"""
    report = run()
    sample = next(s for s in report.samples if s.name == "pdf_table")
    assert sample.bbox_iou is not None
    assert sample.bbox_iou >= 0.8, sample.bbox_iou
    assert "min_bbox_iou" in runner.load_thresholds()["per_format"]["pdf"]


def test_cross_page_table_sample_really_has_a_table():
    """「跨页表」样本不能再是纯文本——`expect_tables=0` 等于没有断言。"""
    samples = {s.name: s for s in build_all()}
    gold = samples["pdf_cross_page_table"].gold
    assert gold["expect_tables"] == 1, "跨页表样本的表格期望退化成了 0"
    assert gold["min_pages"] == 2
    assert gold["table_contains"]


# --- 预路由决策汇总（ADR-017 P4） ---------------------------------------


def test_evaluate_sample_records_decision_and_engine_pages(monkeypatch):
    """路由结果里的 `engine__decision` 与 `engine__pages` 要落到样本指标。"""
    sample = Sample(name="unit", format_id="pdf", data=b"", gold={})
    result = ParsedFile(
        schema_version=SCHEMA_VERSION,
        content=[],
        extra={
            "engine__decision": {
                "policy": "test.1",
                "source": "pdf-inspector:classify",
                "pages": [
                    {
                        "page": 0,
                        "labels": ["text"],
                        "candidates": ["pdf-inspector", "pdf-text"],
                        "reason": "policy:test.1:signal:text",
                    }
                ],
            },
            "engine__pages": {"0": "pdf-inspector"},
        },
    )

    class _Outcome:
        pass

    outcome = _Outcome()
    outcome.result = result
    monkeypatch.setattr(runner, "route", lambda *a, **k: outcome)
    metrics = evaluate_sample(sample)

    assert metrics.decision["policy"] == "test.1"
    assert metrics.decision["pages"][0]["candidates"] == ["pdf-inspector", "pdf-text"]
    assert metrics.engine_pages == {"0": "pdf-inspector"}


def test_evaluate_sample_does_not_invent_decision_when_absent(monkeypatch):
    """无计划（或 plugin_hint 旁路）的路由结果不伪造决策记录。"""
    sample = Sample(name="unit", format_id="pdf", data=b"", gold={})
    result = ParsedFile(
        schema_version=SCHEMA_VERSION,
        content=[],
        extra={"engine__pages": {"0": "mineru"}},
    )

    class _Outcome:
        pass

    outcome = _Outcome()
    outcome.result = result
    monkeypatch.setattr(runner, "route", lambda *a, **k: outcome)
    metrics = evaluate_sample(sample)

    assert metrics.decision == {}
    assert metrics.engine_pages == {"0": "mineru"}


def test_decision_summary_groups_label_by_engine_and_counts_misses():
    from pumice.bench.runner import SampleMetrics, summarize_decisions

    samples = [
        SampleMetrics(
            name="a",
            format_id="pdf",
            decision={
                "policy": "test.1",
                "source": "probe",
                "pages": [
                    {
                        "page": 0,
                        "labels": ["text"],
                        "candidates": ["pdf-inspector", "mineru"],
                        "reason": "policy:test.1:signal:text",
                    },
                    {
                        "page": 1,
                        "labels": ["table"],
                        "candidates": ["mineru", "pdf-inspector"],
                        "reason": "policy:test.1:signal:table",
                    },
                ],
            },
            engine_pages={"0": "pdf-inspector", "1": "pdf-inspector"},
        ),
        SampleMetrics(
            name="b",
            format_id="pdf",
            decision={
                "policy": "test.1",
                "source": "probe",
                "pages": [
                    {
                        "page": 0,
                        "labels": ["text"],
                        "candidates": ["pdf-inspector", "mineru"],
                        "reason": "policy:test.1:signal:text",
                    }
                ],
            },
        ),
    ]

    summary = summarize_decisions(samples)

    assert summary["planned_pages"] == 3
    # 第二页计划首候选是 mineru，实际由 pdf-inspector 接住；第三页没有实际引擎
    assert summary["first_candidate_misses"] == 1
    assert summary["by_label_engine"] == {
        "table->pdf-inspector": 1,
        "text->(none)": 1,
        "text->pdf-inspector": 1,
    }


def test_bench_report_json_exposes_decision_summary():
    from pumice.bench.runner import BenchReport, SampleMetrics, summarize_decisions

    samples = [
        SampleMetrics(
            name="unit",
            format_id="pdf",
            decision={
                "policy": "test.1",
                "source": "probe",
                "pages": [
                    {
                        "page": 0,
                        "labels": ["text"],
                        "candidates": ["fast", "heavy"],
                        "reason": "policy:test.1:signal:text",
                    }
                ],
            },
            engine_pages={"0": "fast"},
        )
    ]
    report = BenchReport(samples=samples)
    report.decision_summary = summarize_decisions(samples)
    payload = report.to_json()
    assert payload["decision_summary"]["by_label_engine"] == {"text->fast": 1}
    assert payload["samples"][0]["decision"]["source"] == "probe"
    assert payload["samples"][0]["engine_pages"] == {"0": "fast"}
