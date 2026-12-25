"""显式插件注册表（ADR-002）。

插件表登记实现；格式表（`pumice.plugins.formats`）把格式挂到有序档位上，
同一格式可挂多个插件组成降级链。

依赖在**调用前**检查：缺依赖的插件不进能力池，并给出安装指引，不让请求撞上
ImportError（ADR-002 加载前检查）。

许可与外呼面在**加载时**检查：不合白名单、没声明外呼面的插件不进能力池，
一个插件被拒不影响其余插件照常加载（ADR-009）。
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import shutil
from pathlib import Path

from pumice.admission import AdmissionError, admit_plugin, load_whitelist
from pumice.errors import ParseError
from pumice.external_service import admit_external_service_plugin
from pumice.plugins.base import PluginSpec
from pumice.plugins.formats import FORMAT_BY_ID

logger = logging.getLogger("pumice.registry")

BUILTIN_MODULES = (
    "pumice.plugins.txt",
    "pumice.plugins.markdown",
    "pumice.plugins.pdf",
    "pumice.plugins.pdf_inspector",
    "pumice.plugins.ocr",
    "pumice.plugins.office_docx",
    "pumice.plugins.office_pptx",
    "pumice.plugins.office_xlsx",
    "pumice.plugins.mhtml",
    "pumice.plugins.html",
    "pumice.plugins.xml",
    "pumice.plugins.csv",
    "pumice.plugins.soffice",
    "pumice.plugins.rapidocr",
    "pumice.plugins.mineru",
)

ENV_PLUGIN_MODULES = "PUMICE_PLUGIN_MODULES"

PLUGINS: dict[str, PluginSpec] = {}

# 已登记但还没过准入门禁的插件
CANDIDATES: dict[str, PluginSpec] = {}

# 被准入门禁拒掉的插件：原因记在这里，服务照常起
REJECTED: dict[str, str] = {}

# PATH 之外的常见私有化部署位置
_BIN_DIRS = ("~/bin", "/usr/local/bin", "/opt/homebrew/bin", "/opt/local/bin")

_AVAILABILITY: dict[str, bool] = {}


def register(spec: PluginSpec) -> PluginSpec:
    """登记插件。许可与外呼面的准入门禁在 `load_modules` 里统一过。"""
    if not spec.license_id:
        raise ValueError(f"插件 {spec.name!r} 必须声明 license_id")
    if spec.handler is None and spec.converter is None:
        raise ValueError(f"插件 {spec.name!r} 必须给出 handler 或 converter")
    existing = CANDIDATES.get(spec.name)
    if existing is not None and _identity(existing) != _identity(spec):
        raise ValueError(f"插件 {spec.name!r} 重复注册")
    CANDIDATES[spec.name] = spec
    return spec


def _identity(spec: PluginSpec) -> tuple[str, frozenset[str], str]:
    return (spec.license_id, spec.formats, spec.version)


def get(name: str) -> PluginSpec:
    try:
        return PLUGINS[name]
    except KeyError:
        raise ParseError("unsupported", f"未注册的插件 {name!r}") from None


def load_modules() -> None:
    """导入内置模块与环境变量指定的模块，再过准入门禁。可重复调用。

    被拒的插件记进 REJECTED——不合规插件不能拖垮整个服务的引擎池。
    """
    for module in (*BUILTIN_MODULES, *_env_modules()):
        importlib.import_module(module)
    _apply_admission()


def _apply_admission() -> None:
    """准入检查：过门的进能力池，不过门的记原因。"""
    whitelist = load_whitelist()
    PLUGINS.clear()
    REJECTED.clear()
    for name, spec in CANDIDATES.items():
        try:
            admit_plugin(spec, whitelist)
            if spec.local_service or spec.requires_gpu:
                admit_external_service_plugin(spec, whitelist)
        except AdmissionError as exc:
            REJECTED[name] = str(exc)
            logger.warning(
                "registry.plugin_rejected", extra={"plugin": name, "reason": str(exc)}
            )
        else:
            PLUGINS[name] = spec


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
    try:
        found = shutil.which(name)
    except OSError:
        # PATH 里有不可访问的条目（沙箱、权限被收回的目录）时，
        # shutil.which 会在 stat 上抛错 —— 跳过它继续找后面的目录。
        found = None
    if found:
        return found
    for directory in _BIN_DIRS:
        try:
            candidate = Path(directory).expanduser() / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        except OSError:
            continue
    return None
