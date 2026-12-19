"""分格式基准指标（UG-12）。

对每份语料样本跑一次真实路由，比对 gold 期望，产出机器可读报告。
指标口径按 `docs/plans/capability-upgrade-tasks.md` UG-12：

- 文本召回：gold 里的锚点串有多少出现在解析文本中。
- 表格召回：gold 期望的表格数与实际产出的 TableBlock 数是否一致。
- 表格内容：表格 HTML 里是否含 gold 指定的片段。
- 逐页降级：无文本页样本必须标出降级，且文本页不能被误降级。

阈值当前不设硬门槛（UG-12「先报告不设门槛，标定后再进门禁」），
但 `--gate` 会按 `bench/thresholds.json` 判定，适合作为 CI 门禁的开关。
"""

from __future__ import annotations

import html as html_lib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pumice.bench.corpus import Sample, build_all
from pumice.plugins.registry import load_modules
from pumice.router import route
from pumice.schema import ParsedFile, TableBlock, TextBlock

THRESHOLD_FILE = Path("bench/thresholds.json")

# 文本召回低于此值算样本失败（0..1）
DEFAULT_MIN_TEXT_RECALL = 0.99


@dataclass
class SampleMetrics:
    """单份样本的指标。"""

    name: str
    format_id: str
    ok: bool = True
    text_recall: float = 0.0
    expected_tables: int = 0
    actual_tables: int = 0
    pages: int = 0
    min_pages: int = 0
    degraded: bool = False
    degraded_reason: str | None = None
    duration_ms: float = 0.0
    failures: list[str] = field(default_factory=list)

@dataclass
class FormatMetrics:
    """一个格式的汇总指标。"""

    format_id: str
    samples: int = 0
    passed: int = 0
    text_recall: float = 0.0
    table_recall: float = 0.0
    avg_duration_ms: float = 0.0
    failures: list[str] = field(default_factory=list)


@dataclass
class BenchReport:
    """一次基准运行的完整报告。"""

    formats: dict[str, FormatMetrics] = field(default_factory=dict)
    samples: list[SampleMetrics] = field(default_factory=list)
    total_duration_ms: float = 0.0

    @property
    def passed(self) -> bool:
        return all(sample.ok for sample in self.samples)

    def to_json(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "total_duration_ms": round(self.total_duration_ms, 2),
            "formats": {k: asdict(v) for k, v in sorted(self.formats.items())},
            "samples": [asdict(s) for s in self.samples],
        }


def _text_of(result: ParsedFile) -> str:
    """解析文本全集：文本块 + 表格 HTML 的单元格文字。

    表格内容不进 TextBlock，只看文本块会把「表格召回正常但文本召回为 0」
    误判成失败。表格 HTML 里也要抽出可读文字，不能直接拿标签当文本。
    """
    parts = [block.text for block in result.content if isinstance(block, TextBlock)]
    for table in _tables_of(result):
        parts.append(_html_text(table.html))
    return "\n".join(parts)


def _html_text(html: str) -> str:
    """从表格 HTML 里抽可读文字：去标签，单元格之间留分隔。"""
    stripped = re.sub(r"<[^>]+>", "\n", html)
    return html_lib.unescape(stripped)


def _tables_of(result: ParsedFile) -> list[TableBlock]:
    return [block for block in result.content if isinstance(block, TableBlock)]


def _recall(haystack: str, needles: list[str]) -> tuple[float, list[str]]:
    """命中的锚点占比与未命中的锚点清单。"""
    if not needles:
        return 1.0, []
    missing = [needle for needle in needles if needle not in haystack]
    return (len(needles) - len(missing)) / len(needles), missing


def evaluate_sample(sample: Sample) -> SampleMetrics:
    """跑一份样本并比对 gold。"""
    metrics = SampleMetrics(name=sample.name, format_id=sample.format_id)
    started = time.perf_counter()
    try:
        outcome = route(sample.data, sample.format_id)
    except Exception as exc:  # 基准要把引擎异常记成失败，不让整轮中断
        metrics.ok = False
        metrics.failures.append(f"exception:{type(exc).__name__}:{exc}")
        metrics.duration_ms = (time.perf_counter() - started) * 1000
        return metrics
    metrics.duration_ms = (time.perf_counter() - started) * 1000

    result = outcome.result
    text = _text_of(result)
    tables = _tables_of(result)

    expected_text = list(sample.gold.get("text_contains", []))
    recall, missing = _recall(text, expected_text)
    metrics.text_recall = recall
    for needle in missing:
        metrics.failures.append(f"missing_text:{needle}")

    metrics.expected_tables = int(sample.gold.get("expect_tables", 0))
    metrics.actual_tables = len(tables)
    if metrics.expected_tables != metrics.actual_tables:
        metrics.failures.append(
            f"table_count:expected={metrics.expected_tables},actual={metrics.actual_tables}"
        )

    html = "\n".join(table.html for table in tables)
    for needle in sample.gold.get("table_contains", []):
        if needle not in html:
            metrics.failures.append(f"missing_table_content:{needle}")

    metrics.pages = len({block.page_number for block in result.content})
    metrics.min_pages = int(sample.gold.get("min_pages", 0))
    if metrics.pages < metrics.min_pages:
        metrics.failures.append(f"pages:expected>={metrics.min_pages},actual={metrics.pages}")

    metrics.degraded = result.diagnostics.degraded
    metrics.degraded_reason = result.diagnostics.degraded_reason
    if sample.gold.get("expect_degraded") and not metrics.degraded:
        metrics.failures.append("expected_degraded:false")
    if sample.gold.get("expect_not_degraded") and metrics.degraded:
        metrics.failures.append(f"unexpected_degraded:{metrics.degraded_reason}")

    extra_blob = json.dumps(result.extra, ensure_ascii=False, default=str)
    for needle in sample.gold.get("extra_contains", []):
        if needle not in extra_blob:
            metrics.failures.append(f"missing_extra:{needle}")

    warning_blob = "\n".join(result.diagnostics.warnings)
    for needle in sample.gold.get("warnings_contain", []):
        if needle not in warning_blob:
            metrics.failures.append(f"missing_warning:{needle}")

    metrics.ok = not metrics.failures
    return metrics


def run(samples: list[Sample] | None = None) -> BenchReport:
    """跑完整基准，产出报告。"""
    load_modules()
    report = BenchReport()
    started = time.perf_counter()

    grouped: dict[str, list[SampleMetrics]] = {}
    for sample in samples if samples is not None else build_all():
        metrics = evaluate_sample(sample)
        report.samples.append(metrics)
        grouped.setdefault(sample.format_id, []).append(metrics)

    for format_id, items in sorted(grouped.items()):
        passed = sum(1 for item in items if item.ok)
        recalls = [item.text_recall for item in items]
        table_hits = sum(1 for item in items if item.expected_tables == item.actual_tables)
        fmt = FormatMetrics(
            format_id=format_id,
            samples=len(items),
            passed=passed,
            text_recall=sum(recalls) / len(recalls) if recalls else 0.0,
            table_recall=table_hits / len(items) if items else 0.0,
            avg_duration_ms=sum(item.duration_ms for item in items) / len(items),
            failures=[f"{item.name}:{item.failures}" for item in items if not item.ok],
        )
        report.formats[format_id] = fmt

    report.total_duration_ms = (time.perf_counter() - started) * 1000
    return report


def load_thresholds(path: str | Path | None = None) -> dict[str, Any]:
    """读取阈值配置；文件不存在时用默认口径。"""
    target = Path(path) if path else THRESHOLD_FILE
    if not target.exists():
        return {"min_text_recall": DEFAULT_MIN_TEXT_RECALL, "per_format": {}}
    return json.loads(target.read_text(encoding="utf-8"))


def check(report: BenchReport, thresholds: dict[str, Any] | None = None) -> list[str]:
    """按阈值判定，返回问题清单（空清单才算过）。"""
    limits = thresholds if thresholds is not None else load_thresholds()
    default_min = float(limits.get("min_text_recall", DEFAULT_MIN_TEXT_RECALL))
    per_format = limits.get("per_format", {})
    problems: list[str] = []
    for format_id, fmt in sorted(report.formats.items()):
        limit = float(per_format.get(format_id, {}).get("min_text_recall", default_min))
        if fmt.text_recall < limit:
            problems.append(
                f"{format_id}:text_recall={fmt.text_recall:.4f}<{limit:.4f}"
            )
        for failure in fmt.failures:
            problems.append(f"{format_id}:{failure}")
    return problems
