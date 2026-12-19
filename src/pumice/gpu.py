"""GPU 准入（ADR-008 细则：GPU 插件默认不加载，arm64 默认禁用）。

ADR-008 的硬要求是「CPU-only 必须可用，GPU 可选」——GPU 路径不能成为
硬依赖。它落到代码上是三件事：

1. `requires_gpu=True` 的插件**默认不加载**，要显式点名才进能力池。
2. 机器上没有可见 GPU 时直接拒载，而不是等到请求期才发现跑不动。
3. arm64 默认禁用 GPU 路径——`onnxruntime-gpu` 没有 aarch64 wheel，
   CUDA 也不存在（ADR-008 细则与 07 §五实测）。

GPU 探测不引入新依赖：读 `CUDA_VISIBLE_DEVICES` 与 `/dev/nvidia*`，
再问 PyTorch 有没有可用 device（装了 torch 才问，问不到就算没有）。
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_ENABLE_GPU = "PUMICE_ENABLE_GPU"

# 客户点名才加载的 GPU 插件（逗号分隔）
ENV_GPU_PLUGINS = "PUMICE_GPU_PLUGINS"

# arm64 上默认禁用 GPU 路径；客户可显式放开（Jetson 等自带 CUDA 的机器）
ENV_ALLOW_GPU_ARM64 = "PUMICE_ALLOW_GPU_ARM64"

_ARM64 = ("aarch64", "arm64")


def _flag(name: str) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def is_arm64() -> bool:
    """当前平台是不是 arm64。"""
    import platform

    return platform.machine().lower() in _ARM64


def gpu_allowed() -> bool:
    """GPU 路径在这台机器上是否允许启用。

    两道闸：架构（arm64 默认关）与实际设备（没有 GPU 就别装）。
    """
    if is_arm64() and not _flag(ENV_ALLOW_GPU_ARM64):
        return False
    return gpu_present()


def gpu_present() -> bool:
    """这台机器上有没有可用的 GPU。"""
    devices = os.environ.get("CUDA_VISIBLE_DEVICES", "")
    if devices.strip() not in ("", "-1"):
        return True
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


def enabled_gpu_plugins() -> frozenset[str]:
    """客户点名的 GPU 插件。"""
    raw = os.environ.get(ENV_GPU_PLUGINS, "")
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def gpu_enabled_globally() -> bool:
    """全局开关。关掉时所有 GPU 插件都不加载。"""
    return _flag(ENV_ENABLE_GPU)


def admit_gpu_plugin(spec, whitelist) -> None:
    """GPU 插件的准入检查。不满足抛 AdmissionError。

    与许可门禁分开：许可不达标是「这个组件不该进栈」，GPU 不达标是
    「这台机器跑不了」，两者都要在加载期说清楚。

    GPU 插件还要在白名单的 `gpu_plugins` 段登记——那一段记的是算力
    要求与服务形态，不是许可例外（许可仍按 `default_licenses` 判定）。
    """
    from pumice.admission import AdmissionError

    entry = whitelist.gpu_plugins.get(spec.name)
    if entry is None:
        raise AdmissionError(
            f"插件 {spec.name!r} 需要 GPU，白名单文件的 gpu_plugins 段里没有登记"
        )
    if entry.get("license_id") != spec.license_id:
        raise AdmissionError(
            f"插件 {spec.name!r} 的 license_id {spec.license_id!r} "
            f"与白名单登记的 {entry.get('license_id')!r} 不一致"
        )
    if not gpu_enabled_globally():
        raise AdmissionError(
            f"插件 {spec.name!r} 需要 GPU，未开启 {ENV_ENABLE_GPU}"
        )
    if spec.name not in enabled_gpu_plugins():
        raise AdmissionError(
            f"插件 {spec.name!r} 需要 GPU，需在 {ENV_GPU_PLUGINS} 里点名"
        )
    if is_arm64() and not _flag(ENV_ALLOW_GPU_ARM64):
        raise AdmissionError(
            f"插件 {spec.name!r} 需要 GPU，arm64 默认禁用（{ENV_ALLOW_GPU_ARM64} 可放开）"
        )
    if not gpu_present():
        raise AdmissionError(f"插件 {spec.name!r} 需要 GPU，本机没有可用 GPU")
