"""GPU OCR 插件形态：转发到本机常驻的 GPU OCR 服务。

Pumice 的解析任务跑在受内存上限约束的子进程里（NFR-LIM-11：2 GB），
GPU OCR 的常驻内存远超这个数——权重本身 1.9–6.7 GB，加 KV cache 与
CUDA 运行时缓冲。所以 GPU OCR 不能像 Tesseract 那样在插件里 import 引擎，
必须跑成独立的常驻服务，Pumice 侧只做 HTTP 客户端。

这条路径的三个约束：

1. **不 import GPU 栈**。插件只依赖 `httpx`（已在默认依赖里），GPU 运行时
   装在服务侧。Pumice 镜像因此不需要 CUDA、不需要 torch。
2. **本机 IPC 不是出网**。服务地址必须在回环地址上；连非回环地址按出网
   外呼处理，气隙模式下拒载（`local_service` 与 `egress` 分开声明）。
3. **服务不可用时明确降级**。插件返回空块让路由升档或走兜底，不把
   GPU 服务的异常当成文档错误抛给客户端。

服务协议走 OpenAI 兼容的 `/v1/chat/completions`：PaddleOCR-VL 官方
`paddleocr genai_server --backend vllm` 与 Unlimited-OCR 的 SGLang server
都是这个形状，插件因而能对接任意一个。
"""

from __future__ import annotations

import base64
import os
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock

# 服务基址：默认指向本机 vLLM/SGLang 常用端口
ENV_SERVICE_URL = "PUMICE_GPU_OCR_URL"
DEFAULT_SERVICE_URL = "http://127.0.0.1:8118"

# 单次请求超时。GPU 服务排队可能较慢，但要短于 NFR-LIM-9 的 120 s 总预算。
ENV_TIMEOUT_S = "PUMICE_GPU_OCR_TIMEOUT"
DEFAULT_TIMEOUT_S = 60.0

# 请求体里的模型名，各服务自定
ENV_MODEL = "PUMICE_GPU_OCR_MODEL"
DEFAULT_MODEL = "PaddleOCR-VL"

# 识别的提示词模板。占位符 {image} 会被替换成 data URI。
PROMPT = (
    "OCR this page image into Markdown. "
    "Preserve reading order, table structure (as HTML tables), and list hierarchy. "
    "Output only the document content."
)

_LOOPBACK_PREFIXES = ("http://127.0.0.1", "http://localhost", "http://[::1]")


def _service_url() -> str:
    return os.environ.get(ENV_SERVICE_URL, DEFAULT_SERVICE_URL).rstrip("/")


def _timeout() -> float:
    raw = os.environ.get(ENV_TIMEOUT_S, "").strip()
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT_S
    return value if value > 0 else DEFAULT_TIMEOUT_S


def _model() -> str:
    return os.environ.get(ENV_MODEL, DEFAULT_MODEL)


def is_loopback(url: str) -> bool:
    """服务地址是否在回环上。GPU 服务必须在本机——远程调用是出网外呼。"""
    return url.startswith(_LOOPBACK_PREFIXES)


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _image_data_uri(data: bytes, mime: str) -> str:
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _build_request(data: bytes, mime: str, model: str) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": _image_data_uri(data, mime)},
                    },
                ],
            }
        ],
        "temperature": 0,
        "max_tokens": 8192,
    }


def _extract_text(payload: dict[str, Any]) -> str:
    """从 OpenAI 兼容响应里取文本。取不到就当空——空结果让路由升档。"""
    choices = payload.get("choices") or []
    for choice in choices:
        message = choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content
        # 多模态响应可能把文本拆成数组
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            joined = "".join(parts).strip()
            if joined:
                return joined
    return ""


def _post_json(url: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    import httpx

    try:
        response = httpx.post(url, json=body, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        raise ParseError("corrupt", f"GPU OCR 服务返回错误 {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        # 连不上不是文档问题，是服务不可用——降级，不当解析失败
        raise ParseError("unsupported", "GPU OCR 服务不可用") from exc
    except ValueError as exc:
        raise ParseError("corrupt", "GPU OCR 服务返回的不是合法 JSON") from exc


def _text_blocks(text: str, page_number: int) -> tuple[TextBlock, ...]:
    if not text.strip():
        return ()
    blocks: list[TextBlock] = []
    offset = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        blocks.append(
            TextBlock(
                page_number=page_number,
                page_label=str(page_number + 1),
                text=stripped,
                char_start=offset,
                char_end=offset + _utf16_len(stripped),
                char_basis="utf16",
            )
        )
        offset += _utf16_len(stripped) + 1
    return tuple(blocks)


def parse_gpu_ocr_image(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """图片转发到 GPU OCR 服务。"""
    url = f"{_service_url()}/v1/chat/completions"
    if not is_loopback(_service_url()):
        raise ParseError("unsupported", "GPU OCR 服务地址必须在本机回环上")
    mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    payload = _post_json(url, _build_request(data, mime, _model()), _timeout())
    text = _extract_text(payload)
    blocks = _text_blocks(text, 0)
    return [
        PageResult(
            page_number=0,
            blocks=blocks,
            engine_id="gpu-ocr",
            warnings=() if blocks else ("gpu_ocr_empty_result",),
        )
    ]


register(
    PluginSpec(
        name="gpu-ocr",
        formats=frozenset({"png", "jpg", "jpeg", "webp", "tiff", "bmp", "gif"}),
        license_id="Apache-2.0",
        dependencies=("httpx",),
        handler=parse_gpu_ocr_image,
        requires_gpu=True,
        egress=(),
        local_service=("127.0.0.1:8118",),
        install_hint="装 GPU OCR 服务端并设 PUMICE_ENABLE_GPU=1、PUMICE_GPU_PLUGINS=gpu-ocr",
    )
)
