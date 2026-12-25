"""预路由策略表（ADR-017）。

策略表是**纯数据**：规则按序匹配页标签，给出「必须声明哪些能力」与
「优先把谁排前」。它不执行引擎、不写结果，只决定候选顺序。

默认表内嵌（`DEFAULT_RULES`）；可用 `PUMICE_ROUTING_POLICY` 指向 JSON 文件
覆盖——文件缺/坏时记录 warning 并退回默认，不静默吞掉。

规则字段（JSON 与 `PolicyRule` 一一对应）：

```json
{"version": "2026-12-25.1",
 "rules": [
   {"when": ["table"], "require": ["table_structure"],
    "preferCapabilities": ["table_structure"], "reason": "signal:table"}
 ]}
```

- `when`：页标签集合，**全部满足**才命中；空 = 兜底。
- `require`：候选引擎必须声明的能力。命中后声明不足的引擎不会被排前面；
  过滤后为空则该页回到原档位顺序。
- `prefer`：显式引擎名，按列出顺序优先（只允许词表内引擎名）。
- `preferCapabilities` / `preferCostClass`：按声明能力与代价档位挑「优先组」。
- `reason`：写进决策记录（`policy:signal:table`）。
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pumice.plugins.signals import CAPABILITIES, COST_CLASSES
from pumice.routing.signals import PAGE_LABELS

logger = logging.getLogger("pumice.routing")

#: 默认策略表版本。改规则必须改版本——决策记录靠它归因。
DEFAULT_VERSION = "2026-12-25.1"

#: 环境变量：指向覆盖默认策略表的 JSON 文件（可选）。
ENV_ROUTING_POLICY = "PUMICE_ROUTING_POLICY"


@dataclass(frozen=True)
class PolicyRule:
    """一条策略规则。纯数据，无状态、无耗时字段。"""

    when: frozenset[str] = frozenset()
    require: frozenset[str] = frozenset()
    prefer: tuple[str, ...] = ()
    prefer_capabilities: frozenset[str] = frozenset()
    prefer_cost_class: str = ""
    reason: str = ""

    def matches(self, labels: Iterable[str]) -> bool:
        """`when` 全部出现在页标签里才算命中；空 = 兜底。"""
        wanted = self.when
        return wanted <= set(labels)


@dataclass(frozen=True)
class RoutingPolicy:
    """一张策略表：版本 + 有序规则。"""

    version: str = DEFAULT_VERSION
    rules: tuple[PolicyRule, ...] = ()


#: 默认策略表 v1（ADR-017 §3.1）。只表达能由现有信号直接判定的粗规则：
#: - 扫描页 → 声明 `ocr` 的引擎排前（当前首档只有 MinerU 声明；
#:   OCR 档本身仍在原链里，预路由不负责把它提上来）；
#: - 表格页 / 复杂版面 → 声明 `table_structure` / `layout` 的引擎排前；
#: - 空白页 → 保持档位顺序（不花钱送重引擎）；
#: - 其余文本页 → 声明 `text_layer` 且 `cost_class=fast` 的引擎排前
#:   （干净页不再先付 MinerU 的代价）。
#:
#: 阈值与「表格页是否直达 MinerU」要等 P4 同语料基准标定后再改。
DEFAULT_RULES: tuple[PolicyRule, ...] = (
    PolicyRule(
        when=frozenset({"ocr"}),
        require=frozenset({"ocr"}),
        prefer_capabilities=frozenset({"ocr"}),
        reason="signal:ocr",
    ),
    PolicyRule(
        when=frozenset({"table"}),
        require=frozenset({"table_structure"}),
        prefer_capabilities=frozenset({"table_structure"}),
        reason="signal:table",
    ),
    PolicyRule(
        when=frozenset({"layout"}),
        require=frozenset({"layout"}),
        prefer_capabilities=frozenset({"layout"}),
        reason="signal:layout",
    ),
    PolicyRule(
        when=frozenset({"blank"}),
        reason="signal:blank",
    ),
    PolicyRule(
        when=frozenset({"text"}),
        prefer_capabilities=frozenset({"text_layer"}),
        prefer_cost_class="fast",
        reason="signal:text",
    ),
)

DEFAULT_POLICY = RoutingPolicy(version=DEFAULT_VERSION, rules=DEFAULT_RULES)


def _as_str_set(value: Any, *, name: str, field: str) -> frozenset[str]:
    if value is None:
        return frozenset()
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{name}: {field} 必须是字符串数组")
    return frozenset(value)


def _as_str_tuple(value: Any, *, name: str, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{name}: {field} 必须是字符串数组")
    return tuple(value)


def _parse_rule(raw: Any, *, index: int) -> PolicyRule:
    name = f"rules[{index}]"
    if not isinstance(raw, dict):
        raise ValueError(f"{name} 必须是对象")
    rule = PolicyRule(
        when=_as_str_set(raw.get("when"), name=name, field="when"),
        require=_as_str_set(raw.get("require"), name=name, field="require"),
        prefer=_as_str_tuple(raw.get("prefer"), name=name, field="prefer"),
        prefer_capabilities=_as_str_set(
            raw.get("preferCapabilities"), name=name, field="preferCapabilities"
        ),
        prefer_cost_class=str(raw.get("preferCostClass") or ""),
        reason=str(raw.get("reason") or ""),
    )
    unknown_labels = rule.when - PAGE_LABELS
    if unknown_labels:
        raise ValueError(f"{name}: 未知页标签 {sorted(unknown_labels)}")
    unknown_caps = (rule.require | rule.prefer_capabilities) - CAPABILITIES
    if unknown_caps:
        raise ValueError(f"{name}: 未知能力 {sorted(unknown_caps)}")
    if rule.prefer_cost_class and rule.prefer_cost_class not in COST_CLASSES:
        raise ValueError(f"{name}: 未知 cost_class {rule.prefer_cost_class!r}")
    if not rule.reason:
        raise ValueError(f"{name}: 必须给 reason")
    return rule


def parse_policy(payload: Any) -> RoutingPolicy:
    """把 JSON 形状解析成 `RoutingPolicy`；非法抛 `ValueError`。"""
    if not isinstance(payload, dict):
        raise ValueError("策略文件顶层必须是对象")
    version = payload.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("策略文件必须给 version")
    raw_rules = payload.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise ValueError("策略文件的 rules 必须是非空数组")
    rules = tuple(_parse_rule(item, index=index) for index, item in enumerate(raw_rules))
    return RoutingPolicy(version=version.strip(), rules=rules)


def load_policy(path: str | Path | None = None) -> RoutingPolicy:
    """读取策略文件；未配置返回默认，文件坏/缺 → warning + 默认（不静默吞）。"""
    target = path if path is not None else os.environ.get(ENV_ROUTING_POLICY, "").strip()
    if not target:
        return DEFAULT_POLICY
    try:
        payload = json.loads(Path(target).expanduser().read_text(encoding="utf-8"))
        return parse_policy(payload)
    except (OSError, ValueError) as exc:
        logger.warning(
            "routing.policy_fallback",
            extra={"path": str(target), "reason": str(exc)},
        )
        return DEFAULT_POLICY


def resolve_policy(policy: RoutingPolicy | None = None) -> RoutingPolicy:
    """显式传入优先；否则读环境变量/默认。"""
    if policy is not None:
        return policy
    return load_policy()
