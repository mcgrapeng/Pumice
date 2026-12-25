"""页级预路由（ADR-017）。

把「这页是什么」（页信号）+「引擎能干什么」（能力声明，ADR-016）+ 策略表
组合成**逐页有序候选列表**。只产出顺序，不执行引擎、不写结果——执行仍只
走 `pumice.router.route()`（ADR-005 单一路径）。

无信号（无 probe / 返回 None / 失败）时返回 None，整条链退回原档位顺序。
"""

from __future__ import annotations

from pumice.routing.policy import (
    DEFAULT_POLICY,
    DEFAULT_RULES,
    ENV_ROUTING_POLICY,
    PolicyRule,
    RoutingPolicy,
    load_policy,
    resolve_policy,
)
from pumice.routing.preroute import (
    PagePlan,
    PreRoutePlan,
    decision_payload,
    plan_runs,
    pre_route,
    span_segments,
)

__all__ = [
    "DEFAULT_POLICY",
    "DEFAULT_RULES",
    "ENV_ROUTING_POLICY",
    "PagePlan",
    "PolicyRule",
    "PreRoutePlan",
    "RoutingPolicy",
    "decision_payload",
    "load_policy",
    "plan_runs",
    "pre_route",
    "resolve_policy",
    "span_segments",
]
