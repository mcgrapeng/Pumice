"""插件子系统。"""

from pumice.plugins.base import (
    Converter,
    EngineContext,
    FormatSpec,
    Handler,
    PageResult,
    PluginSpec,
    Tier,
)
from pumice.plugins.formats import FORMAT_BY_ID, detect_format, format_for_extension
from pumice.plugins.registry import (
    BUILTIN_MODULES,
    ENV_PLUGIN_MODULES,
    PLUGINS,
    available,
    find_binary,
    format_available,
    get,
    load_modules,
    register,
)

__all__ = [
    "BUILTIN_MODULES",
    "ENV_PLUGIN_MODULES",
    "FORMAT_BY_ID",
    "PLUGINS",
    "Converter",
    "EngineContext",
    "FormatSpec",
    "Handler",
    "PageResult",
    "PluginSpec",
    "Tier",
    "available",
    "detect_format",
    "find_binary",
    "format_available",
    "format_for_extension",
    "get",
    "load_modules",
    "register",
]
