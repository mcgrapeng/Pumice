"""性能基准台架（NFR-PERF-1..7）。

与 `bench/runner.py` 的质量基准分开：那边看「解析得对不对」，这边看
「解析得多快」。两者共用同一套语料（`bench/corpus.py`），保证对比有意义。

采集口径：
- 每份样本跑 ``--repeats`` 轮，取每轮的墙钟耗时（毫秒）。
- 报告 P50 / P95 / P99 —— NFR-PERF 的判定线是 P95 与 P99。
- 首轮单独标为 ``cold_ms``：每任务新进程的模型/权重加载开销集中在首轮，
  ADR-001 §已知张力 点名了这件事，所以冷热分开报，不混在一起。

阈值在 ``bench/perf-thresholds.json``。``--gate`` 按阈值判定，适合做 CI 门禁。
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pumice.bench.corpus import Sample, build_all, build_perf_samples
from pumice.plugins.registry import load_modules
from pumice.router import route

PERF_THRESHOLD_FILE = Path("bench/perf-thresholds.json")


@dataclass
class PerfSample:
    """单份样本的延迟指标。"""

    name: str
    format_id: str
    repeats: int = 0
    pages: int = 0
    cold_ms: float = 0.0
    min_ms: float = 0.0
    p50_ms: float = 0.0
    p95_ms: float = 0.0
    p99_ms: float = 0.0
    max_ms: float = 0.0
    pages_per_second: float = 0.0
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class PerfReport:
    """一次性能基准的完整报告。"""

    samples: list[PerfSample] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    total_duration_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "samples": [asdict(item) for item in self.samples],
            "errors": list(self.errors),
            "total_duration_s": round(self.total_duration_s, 3),
        }


def percentile(values: list[float], pct: float) -> float:
    """取百分位（最近秩法，样本量小时比线性插值更可解释）。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    if pct <= 0:
        return ordered[0]
    if pct >= 100:
        return ordered[-1]
    # 最近秩：ceil(pct/100 * n)，至少 1
    rank = max(1, int(-(-pct / 100 * len(ordered)) // 1))
    return ordered[min(rank, len(ordered)) - 1]


def measure_sample(sample: Sample, repeats: int) -> PerfSample:
    """跑一份样本，采集延迟分布。"""
    metric = PerfSample(name=sample.name, format_id=sample.format_id, repeats=repeats)
    durations: list[float] = []
    for index in range(repeats):
        start = time.perf_counter()
        try:
            outcome = route(sample.data, sample.format_id)
        except Exception as exc:  # noqa: BLE001 - 基准要记录失败而不是中断
            metric.failures.append(f"第 {index + 1} 轮解析失败：{exc}")
            break
        elapsed_ms = (time.perf_counter() - start) * 1000
        durations.append(elapsed_ms)
        if index == 0:
            metric.cold_ms = round(elapsed_ms, 3)
            metric.pages = _page_count(outcome.result)
            metric.warnings = sorted(_collect_warnings(outcome))
        if not outcome.result.content:
            metric.failures.append(f"第 {index + 1} 轮产出空内容")
    if not durations:
        return metric
    metric.min_ms = round(min(durations), 3)
    metric.p50_ms = round(percentile(durations, 50), 3)
    metric.p95_ms = round(percentile(durations, 95), 3)
    metric.p99_ms = round(percentile(durations, 99), 3)
    metric.max_ms = round(max(durations), 3)
    if metric.pages > 0 and metric.p50_ms > 0:
        metric.pages_per_second = round(metric.pages / (metric.p50_ms / 1000), 2)
    return metric


def _collect_warnings(outcome: Any) -> list[str]:
    """收一份样本首轮的解析告警。

    基准必须报出告警，否则「只处理了 25% 数据」的截断会被一个漂亮的耗时
    数字盖住 —— 数字好看但结论是假的。告警是口径的一部分，不是附注。
    """
    result = getattr(outcome, "result", None)
    diagnostics = getattr(result, "diagnostics", None)
    if diagnostics is None:
        return []
    warnings = [str(item) for item in getattr(diagnostics, "warnings", []) or []]
    if getattr(diagnostics, "truncated", False):
        reasons = [str(item) for item in getattr(diagnostics, "truncate_reasons", []) or []]
        warnings.extend(f"truncated:{reason}" for reason in reasons)
    return warnings


def _page_count(result: Any) -> int:
    pages = getattr(result, "pages", None)
    if pages:
        return len(pages)
    blocks = getattr(result, "content", None) or []
    numbers = {getattr(block, "page_number", 0) for block in blocks}
    return max(len(numbers), 1)


def run_perf(
    repeats: int = 5,
    only: tuple[str, ...] = (),
    corpus: str = "quality",
) -> PerfReport:
    """跑一遍性能基准。

    Args:
        repeats: 每份样本跑几轮（P95/P99 至少要 5 轮才有意义）。
        only: 只跑这些样本名或格式 id。
        corpus: ``quality`` 用能力边界语料，``perf`` 用 NFR 规模的性能语料。
    """
    report = PerfReport()
    load_modules()
    samples = build_perf_samples() if corpus == "perf" else build_all()
    start_all = time.perf_counter()
    for sample in samples:
        if only and sample.format_id not in only and sample.name not in only:
            continue
        report.samples.append(measure_sample(sample, repeats))
    report.total_duration_s = time.perf_counter() - start_all
    return report


# --------------------------------------------------------------------------
# 阈值门禁
# --------------------------------------------------------------------------


def load_perf_thresholds(path: Path | str | None = None) -> dict[str, Any]:
    """读性能阈值。文件不存在时返回空配置（不设门槛）。"""
    target = Path(path) if path else PERF_THRESHOLD_FILE
    if not target.is_file():
        return {}
    return json.loads(target.read_text(encoding="utf-8"))


def check_gate(
    report: PerfReport, thresholds: dict[str, Any]
) -> tuple[bool, list[str]]:
    """按阈值判定。返回 (是否通过, 失败说明)。"""
    failures: list[str] = []
    rules = thresholds.get("samples", {})
    for metric in report.samples:
        rule = rules.get(metric.name)
        if not rule:
            continue
        p95_limit = rule.get("p95_ms")
        if p95_limit is not None and metric.p95_ms > p95_limit:
            failures.append(
                f"{metric.name}：P95 {metric.p95_ms:.0f}ms 超过目标 {p95_limit}ms"
            )
        p99_limit = rule.get("p99_ms")
        if p99_limit is not None and metric.p99_ms > p99_limit:
            failures.append(
                f"{metric.name}：P99 {metric.p99_ms:.0f}ms 超过目标 {p99_limit}ms"
            )
        floor = rule.get("min_pages_per_second")
        if floor is not None and metric.pages_per_second < floor:
            failures.append(
                f"{metric.name}：吞吐 {metric.pages_per_second:.1f} 页/s 低于目标 "
                f"{floor} 页/s"
            )
        if metric.failures:
            failures.append(f"{metric.name}：{'; '.join(metric.failures)}")
        # 截断类告警会让耗时数字失去意义（只处理了一部分数据），阈值里
        # 可以指定哪些告警必须视为失败。
        blocked = rule.get("fail_on_warnings") or []
        if blocked:
            hits = [w for w in metric.warnings if any(key in w for key in blocked)]
            if hits:
                failures.append(f"{metric.name}：解析告警 {'; '.join(hits)}")
    return not failures, failures
