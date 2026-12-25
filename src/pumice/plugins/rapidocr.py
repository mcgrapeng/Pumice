"""RapidOCR 插件：CPU 上的中文 OCR 补位（UG-13）。

Tesseract 的 `chi_sim` 在中文上精度不足（OmniDocBench 归一化编辑距离：
Tesseract 0.551 vs PaddleOCR 0.055，约十倍差距）。RapidOCR 走 ONNX Runtime
跑 PP-OCRv6，精度接近 PaddleOCR，且纯 CPU 可用——这是 GPU 路径之外唯一
能真正补上中英文 OCR 精度的选项。

**它是例外组件，不进默认镜像。** 闭包实测含 MPL-2.0（certifi、tqdm）、
OpenCV wheel 内 LGPL 系、numpy/OpenCV wheel 内 GPL-3.0-with-GCC-exception，
不进 `default_licenses`。客户要在 `PUMICE_ALLOW_EXCEPTION_PLUGINS` 里点名。

三个必须守住的约束：

1. **惰性 import**（ADR-001）：`from rapidocr import RapidOCR` 放在 handler
   体内，不能在模块顶层。顶层 import 会把 27 MB 模型 + onnxruntime +
   OpenCV 拖进服务进程，绕过子进程的内存上限与崩溃隔离。
2. **模型显式指定路径**（NFR-OFF-2 / NFR-SEC-12）：RapidOCR 在模型缺失时
   会 `requests.get` 从 ModelScope 下载。显式给 `model_path` 让下载分支
   不可达——这是让 `egress=()` 成立的唯一办法。
3. **内存 arena 必须关**（NFR-LIM-11 = 2 GB）：ONNX Runtime 的
   `enable_cpu_mem_arena` 开启时内存占用会暴涨（上游自测：5.3 MiB →
   5618.3 MiB）。默认已关，这里显式断言。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import basis_fields
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock

OCR_TIMEOUT_S = 120.0

# 预置模型目录。留空则用 wheel 自带的那份（site-packages/rapidocr/models）。
ENV_MODEL_DIR = "PUMICE_RAPIDOCR_MODEL_DIR"

# 模型文件名。与 wheel 内置的三份一致（default_models.yaml 记录的 basename）。
MODEL_NAMES = (
    "PP-OCRv6_det_small.onnx",
    "PP-OCRv6_rec_small.onnx",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
)

IMAGE_FORMATS = frozenset({"png", "jpg", "jpeg", "gif", "bmp", "tiff", "webp"})


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _model_dir() -> Path | None:
    """预置模型目录。没配就返回 None——走 wheel 自带模型。"""
    raw = os.environ.get(ENV_MODEL_DIR, "").strip()
    return Path(raw).expanduser() if raw else None


def _resolve_models() -> dict[str, str] | None:
    """定位三个模型文件。找不到就返回 None——让调用方走 wheel 内置模型。

    显式路径的作用是「让下载分支不可达」：RapidOCR 在 `model_path` 非空时
    完全不会去 ModelScope 下载。
    """
    directory = _model_dir()
    if directory is None:
        return None
    resolved: dict[str, str] = {}
    for name in MODEL_NAMES:
        path = directory / name
        if not path.is_file():
            raise ParseError(
                "corrupt", f"预置模型缺失：{path}（{ENV_MODEL_DIR} 指向的目录不完整）"
            )
        resolved[name] = str(path)
    return resolved


def _engine_params(models: dict[str, str] | None) -> dict[str, Any]:
    """构造引擎参数。

    键名在 RapidOCR 3.9 与 3.10 之间变过：`enable_cpu_mem_arena` 在 3.9 是
    `EngineConfig.onnxruntime.*`，3.10 重组成了 `Global.*`。硬编码任一版本
    都会让另一个版本直接抛「not a valid key」。所以先读引擎自带的配置
    看哪个键存在，再按实际支持的键设置。
    """
    params: dict[str, Any] = {}
    supported = _supported_keys()
    # NFR-LIM-11：arena 开着会让 ONNX Runtime 的内存占用暴涨（上游自测
    # 5.3 MiB → 5618.3 MiB）。默认已关，这里显式兜住。
    for key in (
        "EngineConfig.onnxruntime.enable_cpu_mem_arena",
        "Global.enable_cpu_mem_arena",
    ):
        if key in supported:
            params[key] = False
            break
    for key in ("EngineConfig.onnxruntime.use_cuda", "Global.use_cuda"):
        if key in supported:
            params[key] = False
            break
    if models is not None:
        # 显式模型路径是让下载分支不可达的关键：RapidOCR 在 model_path
        # 非空时完全不会去 ModelScope 下载。
        params["Det.model_path"] = models["PP-OCRv6_det_small.onnx"]
        params["Rec.model_path"] = models["PP-OCRv6_rec_small.onnx"]
        params["Cls.model_path"] = models["ch_ppocr_mobile_v2.0_cls_mobile.onnx"]
    return params


def _supported_keys() -> set[str]:
    """引擎自带的默认配置里有哪些可设键。"""
    try:
        import rapidocr
        from omegaconf import OmegaConf

        config = Path(rapidocr.__file__).parent / "config.yaml"
        if not config.is_file():
            return set()
        raw = OmegaConf.load(config)
        keys: set[str] = set()
        for section, value in OmegaConf.to_container(raw, resolve=True).items():
            if not isinstance(value, dict):
                continue
            for name in value:
                keys.add(f"{section}.{name}")
                if section == "EngineConfig":
                    for engine, engine_value in value.items():
                        if isinstance(engine_value, dict):
                            for engine_name in engine_value:
                                keys.add(f"{section}.{engine}.{engine_name}")
        return keys
    except Exception:  # noqa: BLE001 - 读不到配置就退回默认行为
        return set()


def _build_engine() -> Any:
    """构造 RapidOCR 引擎。

    惰性 import 是硬要求——见模块 docstring 第 1 条。
    """
    try:
        from rapidocr import RapidOCR  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ParseError("unsupported", "rapidocr 未安装") from exc

    params = _engine_params(_resolve_models())
    try:
        return RapidOCR(params=params)
    except Exception as exc:  # noqa: BLE001 - 引擎初始化失败收敛成稳定错误码
        raise ParseError("corrupt", "rapidocr 引擎初始化失败") from exc


def _text_of(result: Any) -> str:
    """从 RapidOCR 结果里取文本。

    三种形状都要认，否则版本一升就断：
    - 3.9+ 的 `RapidOCROutput` 对象（有 `txts` 属性，不可迭代）；
    - 2.x 的 `(boxes, texts)` 元组；
    - 更早的 `[[box, text, score], ...]` 列表。
    """
    txts = getattr(result, "txts", None)
    if txts is not None:
        return "\n".join(str(item) for item in txts)
    if isinstance(result, tuple) and len(result) == 2:
        texts = result[1]
        if isinstance(texts, (list, tuple)):
            return "\n".join(str(item) for item in texts)
        return str(texts)
    lines: list[str] = []
    for item in result or ():
        text = getattr(item, "text", None)
        if text is None and isinstance(item, (list, tuple)) and len(item) >= 2:
            text = item[1]
        if text:
            lines.append(str(text))
    return "\n".join(lines)


def _recognize(engine: Any, image: bytes) -> str:
    """识别一张图。只传 bytes——传 URL 字符串会让 RapidOCR 去联网拉图。"""
    try:
        result = engine(image)
    except Exception as exc:  # noqa: BLE001 - 引擎异常收敛
        raise ParseError("corrupt", "rapidocr 识别失败") from exc
    return _text_of(result)


def _page_result(index: int, text: str) -> PageResult:
    stripped = text.strip()
    blocks: tuple[TextBlock, ...] = ()
    if stripped:
        blocks = (
            TextBlock(
                page_number=index,
                page_label=str(index + 1),
                text=stripped,
                char_start=0,
                char_end=_utf16_len(stripped),
                # 基底是**本页识别文本**：偏移每页从 0 重新开始。
                **basis_fields(stripped, "page_text"),
            ),
        )
    return PageResult(page_number=index, blocks=blocks, engine_id="rapidocr")


def parse_rapidocr_image(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """图片直识。"""
    engine = _build_engine()
    text = _recognize(engine, data)
    return [_page_result(0, text)]


def parse_rapidocr_pdf(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """扫描版 PDF：先栅格化再识。栅格化靠 poppler 的 pdftoppm。"""
    from pumice.plugins.registry import find_binary
    from pumice.process import CommandTimeout, run

    pdftoppm = find_binary("pdftoppm")
    if pdftoppm is None:
        raise ParseError("unsupported", "环境里没有 pdftoppm")
    engine = _build_engine()

    import tempfile

    results: list[PageResult] = []
    with tempfile.TemporaryDirectory(prefix="pumice-rapidocr-") as tmp:
        source = Path(tmp) / "input.pdf"
        source.write_bytes(data)
        targets = ctx.pages if ctx.pages is not None else None
        if targets is not None and not targets:
            return results
        first = min(targets) + 1 if targets else 1
        last = max(targets) + 1 if targets else None
        cmd = [pdftoppm, "-r", str(_dpi(ctx)), "-png"]
        if targets is not None:
            cmd += ["-f", str(first), "-l", str(last)]
        cmd += [str(source), str(Path(tmp) / "page")]
        try:
            proc = run(cmd, timeout=OCR_TIMEOUT_S)
        except CommandTimeout as exc:
            raise ParseError("corrupt", "pdftoppm 超时") from exc
        if proc.returncode != 0:
            raise ParseError("corrupt", "pdftoppm 无法栅格化该 PDF")
        for image in sorted(Path(tmp).glob("page*.png")):
            index = int(image.stem.split("-")[-1]) - 1
            if targets is not None and index not in targets:
                continue
            text = _recognize(engine, image.read_bytes())
            results.append(_page_result(index, text))
    return results


def _dpi(ctx: EngineContext) -> int:
    try:
        return int(ctx.options.get("ocr_dpi", 150))
    except (TypeError, ValueError):
        return 150


_COMMON = {
    "license_id": "Apache-2.0 AND MPL-2.0",
    "dependencies": ("rapidocr", "onnxruntime"),
    "egress": (),
    "exception": True,
    "install_hint": (
        "pip install rapidocr onnxruntime，并设 "
        "PUMICE_ALLOW_EXCEPTION_PLUGINS=rapidocr,rapidocr-pdf"
    ),
    "capabilities": frozenset({"ocr"}),
    "cost_class": "standard",
}

register(
    PluginSpec(
        name="rapidocr",
        formats=IMAGE_FORMATS,
        handler=parse_rapidocr_image,
        page_select="none",
        **_COMMON,
    )
)

register(
    PluginSpec(
        name="rapidocr-pdf",
        formats=frozenset({"pdf"}),
        handler=parse_rapidocr_pdf,
        page_select="span",
        **_COMMON,
    )
)
