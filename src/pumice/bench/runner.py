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
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pumice.bench import metrics as bench_metrics
from pumice.bench.corpus import Sample, build_all
from pumice.plugins.registry import load_modules
from pumice.router import route
from pumice.schema import ParsedFile, TableBlock, TextBlock

THRESHOLD_FILE = Path("bench/thresholds.json")

# 文本召回低于此值算样本失败（0..1）。与 bench/thresholds.json 的 1.0 对齐——
# 阈值文件缺失时不能静默放宽（research/16 §2.2 漂移项）。
DEFAULT_MIN_TEXT_RECALL = 1.0


@dataclass
class SampleMetrics:
    """单份样本的指标。"""

    name: str
    format_id: str
    ok: bool = True
    text_recall: float = 0.0
    expected_tables: int = 0
    actual_tables: int = 0
    #: 阅读顺序（order_nid，1.0 = 与 gold 序列一致）；None = 该样本无顺序 gold
    order_nid: float | None = None
    #: 顺序 gold 声明的适用引擎（空 = 不限定）；顺序是否被重排由引擎决定，
    #: 换引擎后这条 gold 不再是 Pumice 侧的能力承诺（见 runner 注释）
    order_engines: list[str] = field(default_factory=list)
    #: 本次实际跑的主引擎（`extra.engine__primary`）
    order_engine: str = ""
    #: 非空 = 顺序 gold 对本次引擎不适用，未参与判定（如 engine_out_of_scope:mineru）
    order_note: str = ""
    #: 表格结构的 span F1 与结构相似度；None = 该样本无表格结构 gold
    span_f1: float | None = None
    teds_struct: float | None = None
    #: CJK 字符错误率（中文样本）；None = 非中文样本
    cer: float | None = None
    #: 标题层级序列与金标一致（1.0 = 全对）；None = 无 heading gold
    heading_seq: float | None = None
    #: 块坐标与 gold 的 IoU 均值；None = 无 bbox gold
    bbox_iou: float | None = None
    pages: int = 0
    min_pages: int = 0
    degraded: bool = False
    degraded_reason: str | None = None
    duration_ms: float = 0.0
    failures: list[str] = field(default_factory=list)
    #: 预路由决策（`extra.engine__decision`）；无计划或 plugin_hint 旁路时为空
    decision: dict[str, Any] = field(default_factory=dict)
    #: 每页实际产出引擎（`extra.engine__pages`）
    engine_pages: dict[str, str] = field(default_factory=dict)

@dataclass
class FormatMetrics:
    """一个格式的汇总指标。"""

    format_id: str
    samples: int = 0
    passed: int = 0
    text_recall: float = 0.0
    table_recall: float = 0.0
    order_nid: float | None = None
    span_f1: float | None = None
    teds_struct: float | None = None
    cer: float | None = None
    heading_seq: float | None = None
    bbox_iou: float | None = None
    avg_duration_ms: float = 0.0
    failures: list[str] = field(default_factory=list)


@dataclass
class BenchReport:
    """一次基准运行的完整报告。"""

    formats: dict[str, FormatMetrics] = field(default_factory=dict)
    samples: list[SampleMetrics] = field(default_factory=list)
    total_duration_ms: float = 0.0
    #: 预路由决策汇总（页标签 × 选中引擎），见 `summarize_decisions`
    decision_summary: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(sample.ok for sample in self.samples)

    def to_json(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "total_duration_ms": round(self.total_duration_ms, 2),
            "decision_summary": self.decision_summary,
            "formats": {k: asdict(v) for k, v in sorted(self.formats.items())},
            "samples": [asdict(s) for s in self.samples],
        }


def _record_decision(metrics: SampleMetrics, result: ParsedFile) -> None:
    """把路由结果里的决策与逐页引擎落进样本指标（缺字段就留空，不伪造）。"""
    decision = result.extra.get("engine__decision")
    if isinstance(decision, Mapping):
        metrics.decision = {
            "policy": str(decision.get("policy", "")),
            "source": str(decision.get("source", "")),
            "pages": [
                {
                    "page": int(page.get("page", 0)),
                    "labels": list(page.get("labels", [])),
                    "candidates": list(page.get("candidates", [])),
                    "reason": str(page.get("reason", "")),
                }
                for page in decision.get("pages", [])
                if isinstance(page, Mapping)
            ],
        }
    pages = result.extra.get("engine__pages")
    if isinstance(pages, Mapping):
        metrics.engine_pages = {str(k): str(v) for k, v in pages.items()}


def summarize_decisions(samples: Sequence[SampleMetrics]) -> dict[str, Any]:
    """按「页标签 → 实际引擎」汇总 `engine__decision`（供策略标定）。

    - `planned_pages`：有决策记录的页数；
    - `first_candidate_misses`：实际引擎不是计划首候选的页数（回落/升档信号）；
    - `by_label_engine`：键 `"text->pdf-inspector"` 的页计数，排序后输出。
    """
    by_label_engine: dict[str, int] = {}
    planned = 0
    missed = 0
    for sample in samples:
        pages = sample.decision.get("pages") or []
        for page in pages:
            page_key = str(page.get("page", ""))
            labels = "+".join(str(label) for label in (page.get("labels") or ())) or "unknown"
            engine = sample.engine_pages.get(page_key) or "(none)"
            key = f"{labels}->{engine}"
            by_label_engine[key] = by_label_engine.get(key, 0) + 1
            planned += 1
            candidates = page.get("candidates") or []
            if candidates and engine != "(none)" and engine != candidates[0]:
                missed += 1
    return {
        "planned_pages": planned,
        "first_candidate_misses": missed,
        "by_label_engine": dict(sorted(by_label_engine.items())),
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
    _record_decision(metrics, result)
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

    # 阅读顺序：gold 给有序锚点序列，实际取「文本块按出现序」的锚点序列。
    # 这是能抓到多栏交错的那一项（research/16 §2.2 实跑证据）。
    #
    # **只对声明的引擎判定**：Pumice 自己不重排阅读顺序，PDF 的多栏顺序是
    # pdf-inspector 的栏检测给的（`pdf_blocks` 按 Markdown 行序建块，
    # `route()` 只拼接引擎产出）。换 MinerU / pdf-text 后同一条 gold 未必成立，
    # 那时它衡量的就不是 Pumice 的能力。所以 gold 里带 `order_engines` 时，
    # 主引擎不在清单里就只记不判（order_nid 留 None，不拉低均值也不拦门禁）。
    order_gold = sample.gold.get("order")
    if order_gold:
        order_engines = [str(item) for item in sample.gold.get("order_engines", [])]
        engine = str(result.extra.get("engine__primary", ""))
        metrics.order_engines = order_engines
        metrics.order_engine = engine
        if order_engines and engine not in order_engines:
            metrics.order_note = f"engine_out_of_scope:{engine}"
            order_gold = None
    if order_gold:
        anchors = [str(item) for item in order_gold]
        # 实际阅读顺序 = 锚点在解析文本里的出现位置排序。比的是**锚点的先后**，
        # 不是整块文本对锚点的编辑距离——后者会被锚点之外的正文拉低分。
        positions = [(text.find(anchor), anchor) for anchor in anchors]
        missing_anchors = [anchor for offset, anchor in positions if offset < 0]
        for anchor in missing_anchors:
            metrics.failures.append(f"order_missing_anchor:{anchor}")
        found = sorted(
            ((offset, anchor) for offset, anchor in positions if offset >= 0),
            key=lambda item: item[0],
        )
        actual_order = [anchor for _offset, anchor in found]
        metrics.order_nid = bench_metrics.order_nid(
            [anchor for anchor in anchors if anchor in actual_order], actual_order
        )
        minimum = float(sample.gold.get("min_order_nid", 1.0))
        if metrics.order_nid < minimum:
            metrics.failures.append(
                f"order_nid:{metrics.order_nid:.4f}<{minimum:.4f}"
            )

    # 表格结构：span 集合与结构相似度（合并表头回归最敏感）。
    table_gold = sample.gold.get("table_structure")
    if table_gold:
        gt_grid = bench_metrics.parse_table_grid(str(table_gold))
        pred_grid: dict[tuple[int, int], tuple[int, int, str]] = {}
        for table in tables:
            pred_grid.update(bench_metrics.parse_table_grid(table.html))
        metrics.span_f1 = bench_metrics.span_f1(gt_grid, pred_grid)
        metrics.teds_struct = bench_metrics.teds_struct(gt_grid, pred_grid)
        min_span = float(sample.gold.get("min_span_f1", 1.0))
        min_teds = float(sample.gold.get("min_teds_struct", 0.95))
        if metrics.span_f1 < min_span:
            metrics.failures.append(f"span_f1:{metrics.span_f1:.4f}<{min_span:.4f}")
        if metrics.teds_struct < min_teds:
            metrics.failures.append(
                f"teds_struct:{metrics.teds_struct:.4f}<{min_teds:.4f}"
            )

    # CJK：字符级 CER（阈值与 config.garble_ratio_ceiling 同口径 0.02）。
    cjk_gold = sample.gold.get("cjk_text")
    if cjk_gold is not None:
        metrics.cer = bench_metrics.cer(str(cjk_gold), text)
        ceiling = float(sample.gold.get("max_cer", 0.02))
        if metrics.cer > ceiling:
            metrics.failures.append(f"cer:{metrics.cer:.4f}>{ceiling:.4f}")

    # 标题层级序列：整串相等才算对（1.0/0.0）。这个断言看得见
    # 「标题被标题了但层级错」的回归——文本召回为 1 时它照样能抓到。
    heading_gold = sample.gold.get("heading_seq")
    if heading_gold is not None:
        levels = [getattr(block, "heading_level", None) for block in result.content]
        actual_levels = bench_metrics.heading_sequence(levels)
        expected_levels = bench_metrics.heading_sequence(list(heading_gold))
        metrics.heading_seq = 1.0 if actual_levels == expected_levels else 0.0
        if metrics.heading_seq < 1.0:
            metrics.failures.append(
                f"heading_seq:expected={expected_levels},actual={actual_levels}"
            )

    # 坐标保真度：gold 给“锚点文本 → 期望 bbox”的对应，取命中块的 bbox 算 IoU。
    # 只对声明了 `bbox_iou_min` 的样本判（坐标不在 gold 里就无据可判）。
    bbox_gold = sample.gold.get("bbox_expected")
    if bbox_gold:
        ious: list[float] = []
        for needle, expected in bbox_gold.items():
            block = _block_containing(result, str(needle))
            actual = tuple(block.bbox.model_dump().values()) if block and block.bbox else None
            got = bench_metrics.bbox_iou(tuple(expected), actual)
            ious.append(got)
            if got < float(sample.gold.get("bbox_iou_min", 0.8)):
                metrics.failures.append(f"bbox_iou:{needle}:{got:.3f}")
        metrics.bbox_iou = sum(ious) / len(ious) if ious else None

    # 内容来源分类：gold 给「锚点文本 → 期望 content_origin」。这个断言拦住
    # 「块都解析出来了，但批注/备注/脚注被标成 body」——RAG 切分靠 origin
    # 跳过导航区与注释区，错标了就是错数据，而文本召回依旧是 1。
    origin_gold = sample.gold.get("content_origin_expected")
    if origin_gold:
        for needle, expected_origin in origin_gold.items():
            block = _block_containing(result, str(needle))
            actual_origin = getattr(block, "content_origin", None) if block else None
            if actual_origin != expected_origin:
                metrics.failures.append(
                    f"content_origin:{needle}:expected={expected_origin},actual={actual_origin}"
                )

    # 文档页标签：gold 给「锚点文本 → 期望 page_label」。断言的是「标签跟
    # /PageLabels 走」——恒等于页序的实现在这里会失败，文本召回却仍是 1。
    label_gold = sample.gold.get("page_label_expected")
    if label_gold:
        for needle, expected_label in label_gold.items():
            block = _block_containing(result, str(needle))
            actual_label = getattr(block, "page_label", None) if block else None
            if actual_label != expected_label:
                metrics.failures.append(
                    f"page_label:{needle}:expected={expected_label},actual={actual_label}"
                )

    metrics.ok = not metrics.failures
    return metrics


def _block_containing(result: ParsedFile, needle: str) -> Any:
    """找到包含指定锚点文本的第一个块（用于取它的 bbox 算 IoU）。"""
    for block in result.content:
        text = getattr(block, "text", None) or ""
        if needle in text:
            return block
        html = getattr(block, "html", None) or ""
        if needle in html:
            return block
    return None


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
            order_nid=_mean_optional(item.order_nid for item in items),
            span_f1=_mean_optional(item.span_f1 for item in items),
            teds_struct=_mean_optional(item.teds_struct for item in items),
            cer=_mean_optional(item.cer for item in items),
            heading_seq=_mean_optional(item.heading_seq for item in items),
            bbox_iou=_mean_optional(item.bbox_iou for item in items),
            avg_duration_ms=sum(item.duration_ms for item in items) / len(items),
            failures=[f"{item.name}:{item.failures}" for item in items if not item.ok],
        )
        report.formats[format_id] = fmt

    report.decision_summary = summarize_decisions(report.samples)
    report.total_duration_ms = (time.perf_counter() - started) * 1000
    return report


def _mean_optional(values: Any) -> float | None:
    """有值的项求平均；一个都没有返回 None（不伪造 0）。"""
    present = [float(value) for value in values if value is not None]
    if not present:
        return None
    return sum(present) / len(present)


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
        fmt_limits = per_format.get(format_id, {})
        limit = float(fmt_limits.get("min_text_recall", default_min))
        if fmt.text_recall < limit:
            problems.append(
                f"{format_id}:text_recall={fmt.text_recall:.4f}<{limit:.4f}"
            )
        # table_recall 以前只算不判——飙到 0 也没人知道（research/16 §2.2）。
        if "min_table_recall" in fmt_limits:
            min_table = float(fmt_limits["min_table_recall"])
            if fmt.table_recall < min_table:
                problems.append(
                    f"{format_id}:table_recall={fmt.table_recall:.4f}<{min_table:.4f}"
                )
        for field_name in (
            "min_order_nid",
            "min_span_f1",
            "min_teds_struct",
            "min_heading_seq",
            "min_bbox_iou",
            "max_cer",
        ):
            if field_name not in fmt_limits:
                continue
            metric_name = field_name[4:]
            value = getattr(fmt, metric_name, None)
            if value is None:
                continue
            bound = float(fmt_limits[field_name])
            if field_name.startswith("max_"):
                if value > bound:
                    problems.append(
                        f"{format_id}:{metric_name}={value:.4f}>{bound:.4f}"
                    )
            elif value < bound:
                problems.append(
                    f"{format_id}:{metric_name}={value:.4f}<{bound:.4f}"
                )
        for failure in fmt.failures:
            problems.append(f"{format_id}:{failure}")
    return problems
