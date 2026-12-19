"""外部资源插件的准入（复用客户既有的服务部署 / 外部算力）。

Pumice 有一类插件不能只靠本机跑：它们要么连外部服务（复用客户既有的
MinerU 部署），要么要 GPU 算力。

这类插件**默认不加载**——客户没部署服务、没有 GPU 时，插件留在能力池里
只会让每次解析都留下一条「plugin_unavailable」的噪音。

插件在白名单文件的 `external_services` 段登记：段里写明要哪个环境变量
提供服务地址，以及是否要 GPU。准入规则从白名单读，不在代码里硬编码插件
名——白名单是「装什么」的唯一事实源（ADR-009）。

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

# GPU 路径的总开关与 arm64 例外。
ENV_ENABLE_GPU = "PUMICE_ENABLE_GPU"
ENV_ALLOW_GPU_ARM64 = "PUMICE_ALLOW_GPU_ARM64"

_ARM64 = ("aarch64", "arm64")


def _flag(name: str) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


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


def is_arm64() -> bool:
    """当前平台是不是 arm64。"""
    import platform

    return platform.machine().lower() in _ARM64


def gpu_present() -> bool:
    """这台机器上有没有可用的 GPU。"""
    devices = os.environ.get("CUDA_VISIBLE_DEVICES", "")
    if devices.strip() not in ("", "-1"):
        return True
    from pathlib import Path

    if Path("/dev/nvidiactl").exists() or Path("/dev/nvidia0").exists():
        return True
    return _torch_has_cuda()


def _torch_has_cuda() -> bool:
    """装了 torch 就问它有没有 CUDA；没装或问不到都算没有 GPU。"""
    try:
        import torch  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001 - 没装 torch 是常态，不是错误
        return False
    try:
        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001 - 驱动异常同样按「没有 GPU」处理
        return False


def admit_gpu_plugin(spec, whitelist) -> None:
    """GPU 插件的准入检查。

    ADR-008 的硬要求是「CPU-only 必须可用，GPU 可选」——GPU 路径不能成为
    硬依赖。三道闸：

    1. 白名单的 `external_services` 段要有登记（算力要求不是许可问题，
       但也不能是来路不明的声明）。
    2. 全局开关 `PUMICE_ENABLE_GPU` 要打开。
    3. arm64 默认禁用——`onnxruntime-gpu` 没有 aarch64 wheel，CUDA 也不
       存在（Jetson 系除外，可用 `PUMICE_ALLOW_GPU_ARM64` 放开）。
    """
    entry = whitelist.external_services.get(spec.name)
    if entry is None:
        raise AdmissionError(
            f"插件 {spec.name!r} 需要 GPU，白名单文件的 external_services 段里没有登记"
        )
    if not entry.get("requires_gpu"):
        raise AdmissionError(
            f"插件 {spec.name!r} 声明了 requires_gpu，"
            f"但白名单登记里没写 requires_gpu"
        )
    if not _flag(ENV_ENABLE_GPU):
        raise AdmissionError(
            f"插件 {spec.name!r} 需要 GPU，未开启 {ENV_ENABLE_GPU}"
        )
    if is_arm64() and not _flag(ENV_ALLOW_GPU_ARM64):
        raise AdmissionError(
            f"插件 {spec.name!r} 需要 GPU，arm64 默认禁用（{ENV_ALLOW_GPU_ARM64} 可放开）"
        )
    if not gpu_present():
        raise AdmissionError(f"插件 {spec.name!r} 需要 GPU，本机没有可用 GPU")


def admit_external_service_plugin(spec, whitelist) -> None:
    """外部服务插件的准入检查。不满足抛 AdmissionError。"""
    if spec.requires_gpu:
        admit_gpu_plugin(spec, whitelist)
        return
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
