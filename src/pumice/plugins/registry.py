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
from pumice.plugins.signals import validate_capability_declaration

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
    "pumice.plugins.office_legacy_sheet",
    "pumice.plugins.mhtml",
    "pumice.plugins.html",
    "pumice.plugins.xml",
    "pumice.plugins.csv",
    "pumice.plugins.soffice",
    "pumice.plugins.rapidocr",
    "pumice.plugins.mineru",
)

ENV_PLUGIN_MODULES = "PUMICE_PLUGIN_MODULES"

#: 外部插件包通过 entry points 登记自己（ADR-002「注册通道」写的就是这个
#: group）。装了第三方引擎包就自动进能力池，不用改 `BUILTIN_MODULES`。
#: 想整体关掉外部发现设 `PUMICE_PLUGIN_DISCOVERY=0`。
ENTRY_POINT_GROUP = "pumice.plugins"
ENV_PLUGIN_DISCOVERY = "PUMICE_PLUGIN_DISCOVERY"

#: 只加载点名的插件模块（内置的也不加载）。客户自带引擎集、测试夹具用它。
ENV_PLUGIN_MODULES_ONLY = "PUMICE_PLUGIN_MODULES_ONLY"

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
    # ADR-016：能力声明是插件契约的一部分——词表外的值在注册点拒收，
    # 不能等策略层按字面匹配时静默失效。
    validate_capability_declaration(
        name=spec.name,
        capabilities=spec.capabilities,
        cost_class=spec.cost_class,
        page_select=spec.page_select,
    )
    existing = CANDIDATES.get(spec.name)
    if existing is not None and _identity(existing) != _identity(spec):
        raise ValueError(f"插件 {spec.name!r} 重复注册")
    CANDIDATES[spec.name] = spec
    return spec


def _identity(spec: PluginSpec) -> tuple[object, ...]:
    """插件身份指纹：许可、格式、版本之外，能力声明也算（ADR-016）。"""
    return (
        spec.license_id,
        spec.formats,
        spec.version,
        spec.capabilities,
        spec.cost_class,
        spec.page_select,
    )


def get(name: str) -> PluginSpec:
    try:
        return PLUGINS[name]
    except KeyError:
        raise ParseError("unsupported", f"未注册的插件 {name!r}") from None


def load_modules() -> None:
    """导入内置模块、环境变量点名的模块与 entry points 发现的模块，再过准入门禁。

    被拒的插件记进 REJECTED——不合规插件不能拖垮整个服务的引擎池。
    """
    for module in _module_names():
        importlib.import_module(module)
    # 环境变量可能在 import 之后才设（启动脚本 / 容器 env）——补一次重读。
    from pumice.plugins.formats import apply_engine_overrides

    apply_engine_overrides()
    _apply_admission()


def _module_names() -> tuple[str, ...]:
    """要 import 的模块清单。

    `PUMICE_PLUGIN_MODULES_ONLY=1` 时跳过内置模块——「客户自带引擎集」
    与测试夹具都要这条开关，否则内置引擎永远抢不走。
    """
    modules: list[str] = []
    if not _flag(ENV_PLUGIN_MODULES_ONLY):
        modules.extend(BUILTIN_MODULES)
    modules.extend(_env_modules())
    modules.extend(_entry_point_modules())
    return tuple(modules)


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _discovery_enabled() -> bool:
    """外部发现默认**开**——`PUMICE_PLUGIN_DISCOVERY` 是「关掉」开关。

    设 0/false/off 时才不扫 entry points（气隙审计、或想完全钉住内置栈）。
    与 `PUMICE_PLUGIN_MODULES_ONLY` 相反：那个默认不开，这个默认开。
    """
    raw = os.environ.get(ENV_PLUGIN_DISCOVERY, "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _entry_point_modules() -> tuple[str, ...]:
    """外部插件包声明的模块（entry points，group=`pumice.plugins`）。

    `value` 形如 `mypkg.engine:register_plugin`——我们 import 的是模块部分，
    入口函数由模块自己在 import 时调用 `register()` 完成登记（与内置插件
    同一套形态，不再多一条调用约定）。
    没装任何第三方插件包时这里返回空元组，不影响内置栈。
    """
    if not _discovery_enabled():
        return ()
    try:
        from importlib.metadata import entry_points
    except ImportError:  # pragma: no cover - 标准库，3.8+ 一直有
        return ()
    try:
        eps = entry_points()
        group = (
            eps.select(group=ENTRY_POINT_GROUP)
            if hasattr(eps, "select")
            else eps.get(ENTRY_POINT_GROUP, ())
        )
    except Exception:  # noqa: BLE001 - 元数据损坏不该拖垮服务启动
        logger.warning("registry.entry_points_unreadable")
        return ()
    modules: list[str] = []
    for ep in group:
        value = (getattr(ep, "value", "") or "").strip()
        if not value:
            continue
        modules.append(value.split(":", 1)[0].strip())
    return tuple(m for m in modules if m)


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


def describe_engines() -> dict[str, object]:
    """引擎清单（`/v1/ready` 与 `/ui/api/engines` 共用的唯一实现）。

    以前 `/v1/ready` 是在子进程里内嵌一段 `python -c` 重写一遍遍历——两份
    实现，口径已经跑偏过：探针只看「有没有可用引擎」不看转换器档，于是
    `doc` 在没装 soffice 的机器上探针报 ready、`format_available('doc')` 却
    是 False（上传被 415 拒）。这里把两件事合并成一份。

    返回：
    - `formats[fid]`：`{ready, engines, tiers}`。`ready` 走 `format_available`；
      `engines` 是降级链上有可用引擎的那些（按档位顺序）；`tiers` 是逐档明细
      （哪一档、有哪些插件、哪个可用、为何不可用）。
    - `rejectedPlugins[name]`：准入被拒的原因。
    """
    formats: dict[str, object] = {}
    for format_id, spec in FORMAT_BY_ID.items():
        tiers_payload: list[dict[str, object]] = []
        engines: list[str] = []
        for index, tier in enumerate(spec.tiers):
            converter = None
            target = spec.format_id
            if tier.converter:
                conv_spec = PLUGINS.get(tier.converter)
                converter = {
                    "name": tier.converter,
                    "available": bool(conv_spec and available(conv_spec)),
                }
                if conv_spec is not None:
                    target = conv_spec.output_format or spec.format_id
            members: list[dict[str, object]] = []
            for name in tier.plugins:
                plugin = PLUGINS.get(name)
                rejected = REJECTED.get(name)
                usable = bool(
                    plugin is not None and available(plugin) and target in plugin.formats
                )
                if usable:
                    engines.append(name)
                members.append(
                    {
                        "name": name,
                        "available": usable,
                        "supported": bool(plugin and target in plugin.formats),
                        "licenseId": plugin.license_id if plugin else None,
                        "requiresGpu": bool(plugin and plugin.requires_gpu),
                        "installHint": plugin.install_hint if plugin else "",
                        "rejectedReason": rejected,
                        "capabilities": sorted(plugin.capabilities) if plugin else [],
                        "costClass": plugin.cost_class if plugin else "",
                        "pageSelect": plugin.page_select if plugin else "",
                        "protocol": plugin.protocol if plugin else "",
                    }
                )
            tiers_payload.append(
                {
                    "index": index,
                    "converter": converter,
                    "plugins": members,
                }
            )
        formats[format_id] = {
            "ready": format_available(format_id),
            "engines": engines,
            "defaultEngine": engines[0] if engines else None,
            "tiers": tiers_payload,
        }
    return {"formats": formats, "rejectedPlugins": dict(REJECTED)}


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
