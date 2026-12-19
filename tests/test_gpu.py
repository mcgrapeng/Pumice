"""GPU 准入与 GPU OCR 客户端插件回归。

覆盖 ADR-008 的硬要求：GPU 路径默认不加载、arm64 默认禁用、本机 IPC
不算出网外呼。
"""

from __future__ import annotations

import pytest

from pumice.admission import AdmissionError
from pumice.gpu import (
    ENV_ALLOW_GPU_ARM64,
    ENV_ENABLE_GPU,
    ENV_GPU_PLUGINS,
    admit_gpu_plugin,
    gpu_present,
    is_arm64,
)
from pumice.plugins.base import PluginSpec
from pumice.plugins.gpu_ocr import _build_request, _extract_text, is_loopback
from pumice.plugins.registry import PLUGINS, REJECTED, load_modules


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (ENV_ENABLE_GPU, ENV_GPU_PLUGINS, ENV_ALLOW_GPU_ARM64):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("pumice.gpu.gpu_present", lambda: True)
    # 架构检查先于设备检查（arm64 默认禁用是有意策略），测试要显式定架构。
    monkeypatch.setattr("pumice.gpu.is_arm64", lambda: False)


def _gpu_spec(**kwargs) -> PluginSpec:
    kwargs.setdefault("formats", frozenset({"png"}))
    kwargs.setdefault("license_id", "Apache-2.0")
    kwargs.setdefault("egress", ())
    kwargs.setdefault("requires_gpu", True)
    return PluginSpec(name="gpu-ocr", **kwargs)


def test_gpu_plugin_is_rejected_by_default(monkeypatch):
    """GPU 路径默认不进能力池——ADR-008「GPU 可选，不能当硬依赖」。"""
    load_modules()
    assert "gpu-ocr" not in PLUGINS
    assert "gpu-ocr" in REJECTED
    assert ENV_ENABLE_GPU in REJECTED["gpu-ocr"]


def test_gpu_plugin_needs_explicit_opt_in(monkeypatch):
    """开了全局开关还不够，要点名具体插件。"""
    monkeypatch.setenv(ENV_ENABLE_GPU, "1")
    load_modules()
    assert "gpu-ocr" not in PLUGINS
    assert ENV_GPU_PLUGINS in REJECTED["gpu-ocr"]


def test_gpu_plugin_loads_when_enabled_and_named(monkeypatch):
    monkeypatch.setenv(ENV_ENABLE_GPU, "1")
    monkeypatch.setenv(ENV_GPU_PLUGINS, "gpu-ocr")
    load_modules()
    assert "gpu-ocr" in PLUGINS
    assert "gpu-ocr" not in REJECTED


def test_gpu_plugin_rejected_without_gpu(monkeypatch):
    """声明了 GPU 但机器上没有 GPU：加载期就拒，不等请求期才发现。"""
    monkeypatch.setenv(ENV_ENABLE_GPU, "1")
    monkeypatch.setenv(ENV_GPU_PLUGINS, "gpu-ocr")
    monkeypatch.setattr("pumice.gpu.gpu_present", lambda: False)
    load_modules()
    assert "gpu-ocr" not in PLUGINS
    assert "没有可用 GPU" in REJECTED["gpu-ocr"]


def test_gpu_plugin_rejected_on_arm64_by_default(monkeypatch):
    """arm64 默认禁用 GPU 路径（onnxruntime-gpu 无 aarch64 wheel）。"""
    monkeypatch.setenv(ENV_ENABLE_GPU, "1")
    monkeypatch.setenv(ENV_GPU_PLUGINS, "gpu-ocr")
    monkeypatch.setattr("pumice.gpu.is_arm64", lambda: True)
    load_modules()
    assert "gpu-ocr" not in PLUGINS
    assert "arm64" in REJECTED["gpu-ocr"]


def test_arm64_gpu_can_be_explicitly_allowed(monkeypatch):
    """Jetson 这类自带 CUDA 的机器可以显式放开。"""
    monkeypatch.setenv(ENV_ENABLE_GPU, "1")
    monkeypatch.setenv(ENV_GPU_PLUGINS, "gpu-ocr")
    monkeypatch.setenv(ENV_ALLOW_GPU_ARM64, "1")
    monkeypatch.setattr("pumice.gpu.is_arm64", lambda: True)
    load_modules()
    assert "gpu-ocr" in PLUGINS


def test_admit_gpu_plugin_raises_with_reason(monkeypatch):
    from pumice.admission import load_whitelist

    with pytest.raises(AdmissionError) as excinfo:
        admit_gpu_plugin(_gpu_spec(), load_whitelist())
    assert ENV_ENABLE_GPU in str(excinfo.value)


def test_local_service_is_not_egress():
    """连本机 GPU 服务不是出网外呼：egress 留空，本机服务单独声明。"""
    spec = _gpu_spec(local_service=("127.0.0.1:8118",))
    assert spec.egress == ()
    assert spec.local_service == ("127.0.0.1:8118",)


def test_loopback_detection():
    assert is_loopback("http://127.0.0.1:8118")
    assert is_loopback("http://localhost:8118")
    assert not is_loopback("http://10.0.0.5:8118")
    assert not is_loopback("https://api.example.com")


def test_gpu_present_detects_cuda_visible_devices(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    assert gpu_present() is True
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "-1")
    monkeypatch.setattr("pumice.gpu._torch_has_cuda", lambda: False)
    assert gpu_present() is False


def test_is_arm64_returns_bool():
    assert isinstance(is_arm64(), bool)


def test_gpu_request_uses_openai_compatible_shape():
    body = _build_request(b"\x89PNG\r\n\x1a\n", "image/png", "m")
    assert body["model"] == "m"
    content = body["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_extract_text_reads_string_content():
    payload = {"choices": [{"message": {"content": "识别结果"}}]}
    assert _extract_text(payload) == "识别结果"


def test_extract_text_reads_multimodal_content_array():
    payload = {
        "choices": [
            {"message": {"content": [{"type": "text", "text": "片段一"}, {"type": "text", "text": "二"}]}}
        ]
    }
    assert _extract_text(payload) == "片段一二"


def test_extract_text_returns_empty_on_unknown_shape():
    assert _extract_text({"choices": []}) == ""
    assert _extract_text({"choices": [{"message": {"content": ""}}]}) == ""
