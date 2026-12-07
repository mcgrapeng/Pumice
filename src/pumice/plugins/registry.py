"""显式插件注册表（ADR-002）。

插件表登记实现；格式表（`pumice.plugins.formats`）把格式挂到有序档位上，
同一格式可挂多个插件组成降级链。

依赖在**调用前**检查：缺依赖的插件不进能力池，并给出安装指引，不让请求撞上
ImportError（ADR-002 加载前检查）。
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import shutil
from pathlib import Path

from pumice.errors import ParseError
from pumice.plugins.base import PluginSpec
from pumice.plugins.formats import FORMAT_BY_ID

BUILTIN_MODULES = (
    "pumice.plugins.txt",
    "pumice.plugins.pdf",
    "pumice.plugins.ocr",
    "pumice.plugins.office",
    "pumice.plugins.mhtml",
    "pumice.plugins.soffice",
)

ENV_PLUGIN_MODULES = "PUMICE_PLUGIN_MODULES"

PLUGINS: dict[str, PluginSpec] = {}

# PATH 之外的常见私有化部署位置
_BIN_DIRS = ("~/bin", "/usr/local/bin", "/opt/homebrew/bin", "/opt/local/bin")

_AVAILABILITY: dict[str, bool] = {}


def register(spec: PluginSpec) -> PluginSpec:
    if spec.name in PLUGINS:
        raise ValueError(f"插件 {spec.name!r} 重复注册")
    if not spec.license_id:
        raise ValueError(f"插件 {spec.name!r} 必须声明 license_id")
    if spec.handler is None and spec.converter is None:
        raise ValueError(f"插件 {spec.name!r} 必须给出 handler 或 converter")
    PLUGINS[spec.name] = spec
    return spec


def get(name: str) -> PluginSpec:
    try:
        return PLUGINS[name]
    except KeyError:
        raise ParseError("unsupported", f"未注册的插件 {name!r}") from None


def load_modules() -> None:
    """导入内置模块与环境变量指定的模块。可重复调用。"""
    for module in (*BUILTIN_MODULES, *_env_modules()):
        importlib.import_module(module)


def _env_modules() -> tuple[str, ...]:
    raw = os.environ.get(ENV_PLUGIN_MODULES, "")
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def available(spec: PluginSpec) -> bool:
    """依赖齐不齐。缺依赖的插件不进能力池（ADR-002 加载前检查）。"""
    cached = _AVAILABILITY.get(spec.name)
    if cached is None:
        cached = _probe(spec)
        _AVAILABILITY[spec.name] = cached
    return cached


def _probe(spec: PluginSpec) -> bool:
    for dep in spec.dependencies:
        try:
            if importlib.util.find_spec(dep) is None:
                return False
        except (ImportError, ValueError):
            return False
    return all(find_binary(name) is not None for name in spec.requires_external)


def format_available(format_id: str) -> bool:
    """这个格式有没有能用的引擎。降级链上任意一档可用即为可用。"""
    spec = FORMAT_BY_ID.get(format_id)
    if spec is None:
        return False
    for tier in spec.tiers:
        target = spec.format_id
        if tier.converter:
            converter = PLUGINS.get(tier.converter)
            if converter is None or not available(converter):
                continue
            target = converter.output_format or spec.format_id
        for name in tier.plugins:
            plugin = PLUGINS.get(name)
            if plugin is None or not available(plugin):
                continue
            if target in plugin.formats:
                return True
    return False


def find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for directory in _BIN_DIRS:
        candidate = Path(directory).expanduser() / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None
