"""插件子系统。"""

from pumice.plugins.registry import (
    ENV_PLUGIN_MODULES,
    REGISTRY,
    Handler,
    PluginSpec,
    capability_map,
    get,
    load_modules,
    register,
)

__all__ = [
    "ENV_PLUGIN_MODULES",
    "REGISTRY",
    "Handler",
    "PluginSpec",
    "capability_map",
    "get",
    "load_modules",
    "register",
]
