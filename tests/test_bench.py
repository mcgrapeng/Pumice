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
            TextBlock(page_number=0, text="段落", char_start=0, char_end=2, char_basis="utf16"),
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
