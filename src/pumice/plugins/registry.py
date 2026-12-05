"""显式插件注册表（ADR-002）。

注册表是插件发现的主通道：内置插件写在 `BUILTIN_MODULES`，外部模块通过环境变量
`PUMICE_PLUGIN_MODULES`（逗号分隔的模块路径）追加。`entry_points` 辅通道留待 M2。
插件之间不得互相 import，只能通过注册表发现彼此。
"""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from pumice.errors import ParseError
from pumice.schema import ContentBlock

Handler = Callable[[bytes, Mapping[str, Any]], list[ContentBlock]]

BUILTIN_MODULES = ("pumice.plugins.txt",)

ENV_PLUGIN_MODULES = "PUMICE_PLUGIN_MODULES"


@dataclass(frozen=True)
class PluginSpec:
    name: str
    capabilities: frozenset[str]
    license_id: str
    handler: Handler
    dependencies: tuple[str, ...] = ()


REGISTRY: dict[str, PluginSpec] = {}


def register(spec: PluginSpec) -> PluginSpec:
    if spec.name in REGISTRY:
        raise ValueError(f"插件 {spec.name!r} 重复注册")
    REGISTRY[spec.name] = spec
    return spec


def get(name: str) -> PluginSpec:
    try:
        return REGISTRY[name]
    except KeyError:
        raise ParseError("unsupported", f"未注册的插件 {name!r}") from None


def load_modules() -> None:
    """导入内置模块与环境变量指定的模块。可重复调用，已导入的模块不会重跑。"""
    for module in (*BUILTIN_MODULES, *_env_modules()):
        importlib.import_module(module)


def _env_modules() -> tuple[str, ...]:
    raw = os.environ.get(ENV_PLUGIN_MODULES, "")
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def capability_map() -> dict[str, str]:
    """能力名 → 插件名。同一能力被多个插件声明时取注册顺序靠前者。"""
    mapping: dict[str, str] = {}
    for spec in REGISTRY.values():
        for capability in spec.capabilities:
            mapping.setdefault(capability, spec.name)
    return mapping
