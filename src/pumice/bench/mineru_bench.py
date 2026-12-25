"""MinerU 路径的基准覆盖（UG-16）。

本地文本层路径的基准在 `runner.py`。但生产主路径是 MinerU 服务——它的
输出与本地路径**不同**：

- 表格是服务端识别的，HTML 结构与本地 `pdf-inspector` 的 Markdown 管道表
  解析不同；
- 块切分按视觉版面走（`para_blocks` / `preproc_blocks`），粒度比本地
  逐段解析粗；
- 页码走 `page_idx` 而非列表下标。

所以这套 gold 必须**独立于本地路径的 gold**，不能共用期望值。

跑法（需要真实 MinerU 实例）：

    PUMICE_MINERU_URL=http://<host>:8015/file_parse \
        python3 -m pumice.bench.mineru_bench

没有设 `PUMICE_MINERU_URL` 就跳过——不假装测过。

**为什么单独一套而不是给 runner 加参数**：本地路径是默认栈、每次 CI 都跑；
MinerU 路径要外部服务，CI 里没有。把两者混在一份报告里会让「门禁通过」
的含义变模糊——到底是哪条路径过了。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any

from pumice.bench.corpus import Sample, build_all
from pumice.bench.runner import (
    SampleMetrics,
    _recall,
    _record_decision,
    _tables_of,
    _text_of,
    summarize_decisions,
)

ENV_MINERU_URL = "PUMICE_MINERU_URL"

# MinerU 路径的 gold：按样本名给期望。
#
# 与本地 gold 的差异（2026-12-19 对真实 MinerU 3.2.3 实例实测）：
# - `pdf_table`：服务端识出表格 HTML（`<table><tr><td>NAME</td>...`），
#   本地路径是从 Markdown 管道表解析出来的，两者的 HTML 结构不同——只断言
#   内容，不断言具体标签。
# - `pdf_cross_page_table`：40 行连续文本，服务端会按版面合并成较少的块，
#   所以断言「首行与末行都在」而不断言行数。
# - `pdf_blank_page`：空白页服务端不产块，但会保留页数——断言页数与内容。
MINERU_GOLD: dict[str, dict[str, Any]] = {
    "pdf_columns": {
        "text_contains": [f"LEFT-{i}" for i in range(6)]
        + [f"RIGHT-{i}" for i in range(6)],
        "expect_tables": 0,
    },
    "pdf_table": {
        "text_contains": ["NAME", "VALUE", "alpha", "beta"],
        "expect_tables": 1,
        "table_contains": ["NAME", "alpha", "beta"],
    },
    "pdf_cross_page_table": {
        "text_contains": ["000 ROW-", "039 ROW-"],
        "expect_tables": 0,
    },
    "pdf_blank_page": {
        "text_contains": ["page-one"],
        "expect_tables": 0,
    },
    # MinerU 路径给的是 `str(page_number + 1)`，不读 /PageLabels——这里只断言
    # 文本都在，不断言页标签（本地路径的页标签断言在 `corpus.py` 的 gold 里）。
    "pdf_page_labels": {
        "text_contains": [f"PAGE-LABEL-{index + 1}" for index in range(6)],
        "expect_tables": 0,
    },
}


@dataclass
class MinerUBenchReport:
    """MinerU 路径的基准报告。"""

    samples: list[SampleMetrics] = field(default_factory=list)
    total_duration_ms: float = 0.0
    skipped: str = ""
    decision_summary: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> int:
        return sum(1 for item in self.samples if item.ok)

    def to_json(self) -> dict[str, Any]:
        return {
            "skipped": self.skipped,
            "samples": len(self.samples),
            "passed": self.passed,
            "total_duration_ms": self.total_duration_ms,
            "decision_summary": self.decision_summary,
            "results": [
                {
                    "name": item.name,
                    "format_id": item.format_id,
                    "ok": item.ok,
                    "text_recall": item.text_recall,
                    "tables": item.actual_tables,
                    "duration_ms": item.duration_ms,
                    "decision": item.decision,
                    "engine_pages": item.engine_pages,
                    "failures": item.failures,
                }
                for item in self.samples
            ],
        }


def _evaluate(sample: Sample, gold: dict[str, Any]) -> SampleMetrics:
    """跑一份样本并比对 MinerU 路径的 gold。

    走完整的 `route()` 并用 `plugin_hint="mineru"` 锁定引擎——这套 gold 衡量
    的是 **MinerU 引擎本身**的输出（HTTPS 服务返回的表格 HTML 与本地
    `pdf-inspector` 的 Markdown 管道表不同，见模块 docstring）。

    为什么不走默认路由：ADR-017 预路由生效后，干净文本页会被策略表排到
    `pdf-inspector`（实测同等质量、快 100 倍以上）。默认路由是否该选 MinerU
    由 `runner.py` 的 `decision_summary` 衡量；这里锁定 MinerU 才能保证
    「测的是 MinerU 这条路」，否则 `engine_primary == mineru` 这条断言在
    预路由生效时必然失败。
    """
    from pumice.router import route

    metrics = SampleMetrics(name=sample.name, format_id=sample.format_id)
    started = time.perf_counter()
    try:
        outcome = route(sample.data, sample.format_id, plugin_hint="mineru")
    except Exception as exc:  # 基准要把引擎异常记成失败，不让整轮中断
        metrics.ok = False
        metrics.failures.append(f"exception:{type(exc).__name__}:{exc}")
        metrics.duration_ms = (time.perf_counter() - started) * 1000
        return metrics
    metrics.duration_ms = (time.perf_counter() - started) * 1000

    result = outcome.result
    _record_decision(metrics, result)
    text = _text_of(result)
    tables = _tables_of(result)

    expected_text = list(gold.get("text_contains", []))
    recall, missing = _recall(text, expected_text)
    metrics.text_recall = recall
    for needle in missing:
        metrics.failures.append(f"missing_text:{needle}")

    metrics.expected_tables = int(gold.get("expect_tables", 0))
    metrics.actual_tables = len(tables)
    if metrics.expected_tables != metrics.actual_tables:
        metrics.failures.append(
            f"table_count:expected={metrics.expected_tables},actual={metrics.actual_tables}"
        )

    html = "\n".join(table.html for table in tables)
    for needle in gold.get("table_contains", []):
        if needle not in html:
            metrics.failures.append(f"missing_table_content:{needle}")

    # MinerU 是首选档——产出必须来自它，而不是静默落到本地文本层。
    primary = result.extra.get("engine__primary")
    if primary != "mineru":
        metrics.failures.append(f"engine_primary:expected=mineru,actual={primary}")

    metrics.ok = not metrics.failures
    return metrics


def run() -> MinerUBenchReport:
    """跑 MinerU 路径的基准。"""
    from pumice.plugins.registry import load_modules

    report = MinerUBenchReport()
    if not os.environ.get(ENV_MINERU_URL, "").strip():
        report.skipped = f"未设置 {ENV_MINERU_URL}"
        return report

    # 路由读的是注册表里的插件表——不加载模块就是空表，路由会静默产出空结果。
    load_modules()

    started = time.perf_counter()
    for sample in build_all():
        if sample.format_id != "pdf":
            continue
        gold = MINERU_GOLD.get(sample.name)
        if gold is None:
            continue
        report.samples.append(_evaluate(sample, gold))
    report.decision_summary = summarize_decisions(report.samples)
    report.total_duration_ms = (time.perf_counter() - started) * 1000
    return report


def main() -> int:
    report = run()
    if report.skipped:
        print(f"跳过：{report.skipped}")
        return 0
    for item in report.samples:
        mark = "✓" if item.ok else "✗"
        print(
            f"{mark} {item.name}: 召回 {item.text_recall:.4f}  "
            f"表 {item.actual_tables}/{item.expected_tables}  {item.duration_ms:.0f} ms"
        )
        for failure in item.failures:
            print(f"    - {failure}")
    print(
        f"通过 {report.passed}/{len(report.samples)}  "
        f"总耗时 {report.total_duration_ms:.0f} ms"
    )
    if "--json" in __import__("sys").argv:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    return 0 if report.passed == len(report.samples) else 1


if __name__ == "__main__":
    raise SystemExit(main())
