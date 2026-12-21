"""性能基准台架与畸形语料的测试（NFR-PERF-1..6 / NFR-ISO-1）。

测的是**台架本身可信**与**关键行为没退化**，不是测具体延迟数字——
延迟受机器影响，只在 CI 上按阈值门禁。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pumice.bench.fuzz import EXPECTED_ERROR_CODES, run_fuzz
from pumice.bench.malformed import SEED_IDS, build_malformed_corpus
from pumice.bench.perf import (
    check_gate,
    load_perf_thresholds,
    percentile,
    run_perf,
)
from pumice.plugins.registry import load_modules
from pumice.router import route

THRESHOLD_FILE = Path("bench/perf-thresholds.json")


def test_percentile_picks_nearest_rank() -> None:
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == 50.0
    assert percentile(values, 95) == 95.0
    assert percentile(values, 99) == 99.0
    assert percentile(values, 100) == 100.0
    assert percentile(values, 0) == 1.0


def test_percentile_of_empty_is_zero() -> None:
    assert percentile([], 95) == 0.0


def test_percentile_of_single_value() -> None:
    assert percentile([42.0], 95) == 42.0


def test_malformed_corpus_covers_every_seed() -> None:
    """15 条种子必须都在语料里（research/06 的最小回归用例集）。"""
    corpus = build_malformed_corpus(100)
    seed_ids = {sample.seed_id for sample in corpus}
    assert set(SEED_IDS) <= seed_ids


def test_malformed_corpus_is_deterministic() -> None:
    """同一份代码产出同一批字节——模糊测试才能当回归基线。"""
    first = [sample.data for sample in build_malformed_corpus(60)]
    second = [sample.data for sample in build_malformed_corpus(60)]
    assert first == second


def test_malformed_corpus_reaches_the_target_size() -> None:
    assert len(build_malformed_corpus(1000)) == 1000


def test_malformed_corpus_variants_are_distinct() -> None:
    corpus = build_malformed_corpus(100)
    assert len({sample.data for sample in corpus}) > 50


def test_fuzz_rejects_malformed_input_without_crashing() -> None:
    """NFR-ISO-1：畸形输入不能让服务崩，也不能产出未分类的错误码。"""
    load_modules()
    report = run_fuzz(target=60, isolated_sample_count=3)
    assert report.total == 60
    assert report.service_alive
    assert report.followup_ok
    assert not report.crashes
    assert not report.unexpected_codes


def test_fuzz_error_codes_are_from_the_stable_set() -> None:
    load_modules()
    report = run_fuzz(target=40, isolated_sample_count=0)
    for outcome in report.outcomes:
        assert outcome.error_code is None or outcome.error_code in EXPECTED_ERROR_CODES


def test_fuzz_followup_request_succeeds_after_malformed_input() -> None:
    """畸形输入之后，正常文件仍要能解析。"""
    load_modules()
    run_fuzz(target=30, isolated_sample_count=0)
    outcome = route(b"normal text after fuzzing\n", "txt")
    assert outcome.result.content


def test_perf_report_records_latency_distribution() -> None:
    """性能台架要真的采到 P50/P95/P99，而不是只有一个总数。"""
    load_modules()
    report = run_perf(repeats=2, only=("markdown",))
    assert report.samples
    for sample in report.samples:
        assert sample.p95_ms >= sample.p50_ms
        assert sample.p99_ms >= sample.p95_ms
        assert sample.max_ms >= sample.p99_ms


def test_perf_thresholds_file_matches_the_nfr_targets() -> None:
    """阈值文件要覆盖 NFR-PERF-1/3/4/5 的四个场景。"""
    thresholds = load_perf_thresholds(THRESHOLD_FILE)
    samples = thresholds.get("samples", {})
    for name in ("perf_pdf_10p", "perf_docx_50p", "perf_pptx_100s", "perf_xlsx_100kx20"):
        assert name in samples, f"阈值文件缺 {name}"


def test_perf_gate_fails_when_p95_exceeds_the_threshold() -> None:
    from pumice.bench.perf import PerfReport, PerfSample

    report = PerfReport(
        samples=[
            PerfSample(
                name="perf_pdf_10p",
                format_id="pdf",
                p50_ms=100.0,
                p95_ms=5000.0,
                p99_ms=5000.0,
                pages_per_second=10.0,
            )
        ]
    )
    passed, problems = check_gate(report, load_perf_thresholds(THRESHOLD_FILE))
    assert not passed
    assert any("P95" in problem for problem in problems)


def test_perf_gate_passes_when_within_thresholds() -> None:
    from pumice.bench.perf import PerfReport, PerfSample

    report = PerfReport(
        samples=[
            PerfSample(
                name="perf_pdf_10p",
                format_id="pdf",
                p50_ms=10.0,
                p95_ms=100.0,
                p99_ms=100.0,
                pages_per_second=200.0,
            )
        ]
    )
    passed, problems = check_gate(report, load_perf_thresholds(THRESHOLD_FILE))
    assert passed, problems


def test_perf_thresholds_are_valid_json() -> None:
    data = json.loads(THRESHOLD_FILE.read_text(encoding="utf-8"))
    assert "samples" in data


@pytest.mark.parametrize(
    "seed_id",
    ["pdf_encrypted", "xml_billion_laughs", "xlsx_ghost_dimension"],
)
def test_known_malformed_seeds_are_rejected(seed_id: str) -> None:
    """三条有明确防护的种子必须被明确拒绝，不能静默通过。"""
    load_modules()
    corpus = build_malformed_corpus(100)
    sample = next(item for item in corpus if item.seed_id == seed_id)
    try:
        outcome = route(sample.data, sample.format_id)
        error_code = outcome.error.code if outcome.error else None
    except Exception as exc:  # noqa: BLE001 - 抛错也是明确的拒绝
        error_code = getattr(exc, "code", None)
    assert error_code in EXPECTED_ERROR_CODES, f"{seed_id} 未被分类拒绝：{error_code}"
