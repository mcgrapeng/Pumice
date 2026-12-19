"""外部服务插件的准入（复用客户既有的服务部署）。

Pumice 有两类插件需要连外部服务：

- **GPU OCR 服务**：由 `gpu.py` 管（要 GPU 才准）。
- **MinerU 服务**：由本模块管（只要服务地址配好就行）。

这类插件**默认不加载**——客户没部署服务时，插件留在能力池里只会让每次
解析都留下一条「plugin_unavailable」的噪音。

插件在白名单文件的 `external_services` 段登记：段里写明要哪个环境变量
提供服务地址。准入规则从白名单读，不在代码里硬编码插件名——白名单是
「装什么」的唯一事实源（ADR-009）。

**许可边界**：本模块只管「服务配没配」。插件自身只依赖 `httpx`，不 import
任何服务端的库——服务端依赖闭包里的 AGPL（PyMuPDF）整个留在服务端，
不传染到 Pumice 交付的私有化镜像。
"""

from __future__ import annotations

import os

from pumice.admission import AdmissionError

# MinerU 的 /file_parse 地址。插件从白名单的 external_services 段读到
# 「哪个环境变量提供服务地址」，这个常量是那个变量的名字本身。
ENV_MINERU_URL = "PUMICE_MINERU_URL"


def required_env_for(plugin_name: str, whitelist) -> str | None:
    """这个插件需要哪个环境变量才算配置好。"""
    entry = whitelist.external_services.get(plugin_name)
    if entry is None:
        return None
    return entry.get("service_url_env") or None


def is_configured(plugin_name: str, whitelist) -> bool:
    """插件的外部服务是否已配置。"""
    name = required_env_for(plugin_name, whitelist)
    if name is None:
        return True
    return bool(os.environ.get(name, "").strip())


def admit_external_service_plugin(spec, whitelist) -> None:
    """外部服务插件的准入检查。不满足抛 AdmissionError。"""
    entry = whitelist.external_services.get(spec.name)
    if entry is None:
        # 没在 external_services 段登记的插件不受本规则约束。
        return
    required = entry.get("service_url_env")
    if not required:
        raise AdmissionError(
            f"插件 {spec.name!r} 在 external_services 段登记了，"
            f"但没写 service_url_env"
        )
    if entry.get("license_id") != spec.license_id:
        raise AdmissionError(
            f"插件 {spec.name!r} 的 license_id {spec.license_id!r} "
            f"与白名单登记的 {entry.get('license_id')!r} 不一致"
        )
    if not os.environ.get(required, "").strip():
        raise AdmissionError(
            f"插件 {spec.name!r} 需要外部服务，未设置 {required}"
        )
