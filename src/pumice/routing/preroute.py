"""页级预路由：页信号 + 策略表 + 能力声明 → 逐页有序候选（ADR-017）。

只决定**每页候选引擎的顺序**，不执行引擎、不产出内容；执行仍只走
`pumice.router.route()`（ADR-005 单一路径）。无线索（无 probe / probe 失败 /
无信号）时返回 None，整条链退回原档位顺序。

候选集只来自当前格式「无转换器档位」里已注册且可用的引擎：带转换器的
档位作用于转换后的新文档，页命名空间会被重置，不能按原文档页号排序。
候选集合只做重排，不新增；规则 `require` 命中的是「没声明该能力的引擎
不被排前」，过滤后为空则回退档位顺序。

`page_select=span` 的引擎（MinerU、OCR-PDF）只能接连续区间：若它成为多段
离散页的首选，这些页退回档位顺序（`_demote_discrete_span_pages`），避免
「按 min..max 解析中间页」的成本放大。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pumice.plugins.base import EngineContext, FormatSpec
from pumice.plugins.formats import FORMAT_BY_ID
from pumice.plugins.registry import PLUGINS, available
from pumice.plugins.signals import DocumentSignals, PageSignal
from pumice.routing.policy import PolicyRule, RoutingPolicy, resolve_policy
from pumice.routing.signals import derive_labels

logger = logging.getLogger("pumice.routing")


@dataclass(frozen=True)
class PagePlan:
    """一页的预路由计划。`candidates` 是有序候选引擎名。"""

    page: int
    labels: tuple[str, ...]
    candidates: tuple[str, ...]
    reason: str  # "policy:<version>:<rule>" | "tier_default"


@dataclass(frozen=True)
class PreRoutePlan:
    """整份文档的预路由计划。未覆盖的页走原档位链。"""

    policy_version: str
    source: str
    pages: tuple[PagePlan, ...]
    signals: tuple[PageSignal, ...] = ()
    page_count: int | None = None


def span_segments(pages: Sequence[int]) -> tuple[tuple[int, int], ...]:
    """把页号集合切成极大连续段（闭区间）。空 → ()。"""
    ordered = sorted({int(page) for page in pages})
    if not ordered:
        return ()
    segments: list[tuple[int, int]] = []
    start = prev = ordered[0]
    for page in ordered[1:]:
        if page == prev + 1:
            prev = page
            continue
        segments.append((start, prev))
        start = prev = page
    segments.append((start, prev))
    return tuple(segments)


def _tier_order(spec: FormatSpec, *, skip: Sequence[str]) -> tuple[str, ...]:
    """首档可直接处理的可用引擎，按档位顺序去重（ADR-017 算法第 2 步）。

    只收首档（非转换器档）：更高档位是升级兜底，在 route() 里按原有逐页
    升档模型处理，不由预路由提前提上来。首档是转换器档时整份文档的页
    命名空间会变，不能按原页号排序——返回空元组，预路由整体旁路。
    """
    if not spec.tiers:
        return ()
    first = spec.tiers[0]
    if first.converter:
        return ()
    skipped = set(skip)
    ordered: list[str] = []
    seen: set[str] = set()
    for name in first.plugins:
        if name in seen or name in skipped:
            continue
        plugin = PLUGINS.get(name)
        if plugin is None or not available(plugin):
            continue
        if spec.format_id not in plugin.formats:
            continue
        seen.add(name)
        ordered.append(name)
    return tuple(ordered)


def _probe_signals(
    data: bytes,
    format_id: str,
    order: Sequence[str],
    options: Mapping[str, Any] | None,
) -> tuple[DocumentSignals, str] | None:
    """按档位顺序问 probe，第一个给出信号的赢。异常不拖垮预路由。"""
    ctx = EngineContext(format=format_id, options=options or {})
    for name in order:
        plugin = PLUGINS.get(name)
        if plugin is None or plugin.probe is None:
            continue
        try:
            signals = plugin.probe(data, ctx)
        except Exception as exc:  # noqa: BLE001 - 探针失败 → 退回档位链
            logger.warning(
                "routing.probe_failed",
                extra={"plugin": name, "reason": type(exc).__name__},
            )
            continue
        if signals is None:
            continue
        source = signals.source or f"{name}:probe"
        return signals, source
    return None


def _preferred(rule: PolicyRule, order: Sequence[str]) -> tuple[str, ...]:
    """规则挑出的优先引擎：显式 prefer 名字在前，再按能力/代价档位挑。"""
    picked: list[str] = []
    for name in rule.prefer:
        if name in order and name not in picked:
            picked.append(name)
    if not rule.prefer_capabilities and not rule.prefer_cost_class:
        return tuple(picked)
    for name in order:
        if name in picked:
            continue
        plugin = PLUGINS.get(name)
        if plugin is None:
            continue
        if rule.prefer_capabilities and not rule.prefer_capabilities <= plugin.capabilities:
            continue
        if rule.prefer_cost_class and plugin.cost_class != rule.prefer_cost_class:
            continue
        picked.append(name)
    return tuple(picked)


def _candidates_for_rule(rule: PolicyRule, order: Sequence[str]) -> tuple[str, ...]:
    """按规则重排候选，**候选集合保持与原档位顺序完全一致**（只重排不增删）。

    `require` 起的是降权作用：声明了该能力的引擎进「优先组」，没声明的
    留在后面——不删除是为了能力声明漂移时仍能落到原档位顺序的兜底，与
    ADR-017「候选只重排不新增」「候选集合不变，只变顺序」一致。优先组
    为空时返回原顺序（该页不写计划）。
    """
    base = tuple(order)
    if not base:
        return ()
    if rule.require:
        capable = tuple(
            name
            for name in base
            if (plugin := PLUGINS.get(name)) is not None
            and rule.require <= plugin.capabilities
        )
        if not capable:
            return base
    else:
        capable = base
    preferred = _preferred(rule, capable)
    if not preferred:
        return base
    return preferred + tuple(name for name in base if name not in preferred)


def _plan_pages(
    signals: Sequence[PageSignal],
    order: Sequence[str],
    policy: RoutingPolicy,
) -> tuple[PagePlan, ...]:
    plans: list[PagePlan] = []
    for signal in signals:
        labels = derive_labels(signal)
        for rule in policy.rules:
            if not rule.matches(labels):
                continue
            candidates = _candidates_for_rule(rule, order)
            if candidates == tuple(order):
                break
            plans.append(
                PagePlan(
                    page=signal.page,
                    labels=labels,
                    candidates=candidates,
                    reason=f"policy:{policy.version}:{rule.reason}",
                )
            )
            break
    return tuple(plans)


def _demote_discrete_span_pages(
    plans: Sequence[PagePlan],
) -> tuple[PagePlan, ...]:
    """span 引擎被多段离散页选中时，这些页退回档位顺序（不排计划）。"""
    by_engine: dict[str, list[int]] = {}
    for plan in plans:
        if not plan.candidates:
            continue
        top = plan.candidates[0]
        plugin = PLUGINS.get(top)
        if plugin is None or plugin.page_select != "span":
            continue
        by_engine.setdefault(top, []).append(plan.page)
    dropped: set[tuple[int, str]] = set()
    for engine, pages in by_engine.items():
        if len(span_segments(pages)) <= 1:
            continue
        for page in pages:
            dropped.add((page, engine))
    if not dropped:
        return tuple(plans)
    return tuple(
        plan
        for plan in plans
        if not (plan.candidates and (plan.page, plan.candidates[0]) in dropped)
    )


def pre_route(
    data: bytes,
    format_id: str,
    spec: FormatSpec | None = None,
    plugin_hint: str = "",
    skip: Sequence[str] = (),
    options: Mapping[str, Any] | None = None,
    policy: RoutingPolicy | None = None,
) -> PreRoutePlan | None:
    """产出逐页候选计划；无线索时返回 None（退回档位链）。"""
    if plugin_hint:
        return None
    fmt = spec if spec is not None else FORMAT_BY_ID.get(format_id)
    if fmt is None:
        return None
    order = _tier_order(fmt, skip=skip)
    if not order:
        return None
    probed = _probe_signals(data, format_id, order, options)
    if probed is None:
        return None
    signals, source = probed
    active = resolve_policy(policy)
    pages = _plan_pages(signals.pages, order, active)
    pages = _demote_discrete_span_pages(pages)
    if not pages:
        return None
    page_count = signals.page_count
    if page_count is None and signals.pages:
        page_count = max(item.page for item in signals.pages) + 1
    return PreRoutePlan(
        policy_version=active.version,
        source=source,
        pages=pages,
        signals=tuple(signals.pages),
        page_count=page_count,
    )


def decision_payload(plan: PreRoutePlan) -> dict[str, object]:
    """`extra["engine__decision"]`：纯确定性、无耗时字段（NFR-OFF-3）。"""
    return {
        "policy": plan.policy_version,
        "source": plan.source,
        "pages": [
            {
                "page": item.page,
                "labels": list(item.labels),
                "candidates": list(item.candidates),
                "reason": item.reason,
            }
            for item in plan.pages
        ],
    }


def plan_runs(
    queues: Mapping[int, tuple[str, ...]],
    tier_plugins: Sequence[str],
    page_count: int | None,
) -> list[tuple[str, tuple[int, ...]]]:
    """把「每页候选队列」展开成首档的执行次序 `[(engine, pages), ...]`。

    逐槽位（候选名次）展开，槽位内按档位声明顺序——确定性。未列计划的页
    用原档位顺序（与改动前一致）。`page_select=span` 的引擎按连续段拆开，
    避免离散页被拼成 min..max 连带解析中间页（ADR-017 span 合并约束）。
    """
    universe = set(queues)
    if page_count is not None:
        universe.update(range(max(0, page_count)))
    if not universe:
        return []
    default = tuple(tier_plugins)
    ordered_pages = sorted(universe)
    page_queues = {page: queues.get(page, default) for page in ordered_pages}
    depth = max((len(q) for q in page_queues.values()), default=0)
    runs: list[tuple[str, tuple[int, ...]]] = []
    for slot in range(depth):
        for name in tier_plugins:
            bucket = tuple(
                page
                for page in ordered_pages
                if slot < len(page_queues[page]) and page_queues[page][slot] == name
            )
            if not bucket:
                continue
            plugin = PLUGINS.get(name)
            if plugin is not None and plugin.page_select == "span" and len(bucket) > 1:
                for start, end in span_segments(bucket):
                    runs.append((name, tuple(range(start, end + 1))))
            else:
                runs.append((name, bucket))
    return runs
