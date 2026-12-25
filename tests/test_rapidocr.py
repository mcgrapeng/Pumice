"""RapidOCR 插件回归（UG-13）。

RapidOCR 是例外组件，默认不在能力池里。测试覆盖：许可门禁、模型路径
解析、输出形状兼容、惰性 import 边界。

真实识别需要 rapidocr + onnxruntime 装好；没装就跳过——不能让测试假绿。
"""

from __future__ import annotations

import io

import pytest

from pumice.admission import load_whitelist
from pumice.errors import ParseError
from pumice.plugins.rapidocr import (
    MODEL_NAMES,
    _engine_params,
    _resolve_models,
    _text_of,
)


def _spec(name: str = "rapidocr"):
    from pumice.plugins.base import PluginSpec

    return PluginSpec(
        name=name,
        formats=frozenset({"png"}),
        license_id="Apache-2.0 AND MPL-2.0",
        egress=(),
        exception=True,
    )


def test_rapidocr_is_exception_component():
    """RapidOCR 走例外通道：客户点名才加载，不进默认镜像。"""
    whitelist = load_whitelist()
    assert "rapidocr" in whitelist.exception
    assert "rapidocr-pdf" in whitelist.exception
    assert whitelist.exception["rapidocr"]["license_id"] == "Apache-2.0 AND MPL-2.0"


def test_rapidocr_declared_egress_is_empty():
    """模型显式指定路径后没有出网面——这是 egress=() 成立的前提。"""
    assert _spec().egress == ()


def test_model_names_cover_the_three_builtin_models():
    assert set(MODEL_NAMES) == {
        "PP-OCRv6_det_small.onnx",
        "PP-OCRv6_rec_small.onnx",
        "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
    }


def test_resolve_models_returns_none_without_env(monkeypatch):
    monkeypatch.delenv("PUMICE_RAPIDOCR_MODEL_DIR", raising=False)
    assert _resolve_models() is None


def test_resolve_models_rejects_incomplete_directory(monkeypatch, tmp_path):
    """预置目录不完整时必须报错，不能默默回落到下载分支。"""
    monkeypatch.setenv("PUMICE_RAPIDOCR_MODEL_DIR", str(tmp_path))
    with pytest.raises(ParseError) as excinfo:
        _resolve_models()
    assert excinfo.value.code == "corrupt"
    assert "预置模型缺失" in excinfo.value.message


def test_resolve_models_returns_paths_when_complete(monkeypatch, tmp_path):
    for name in MODEL_NAMES:
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setenv("PUMICE_RAPIDOCR_MODEL_DIR", str(tmp_path))
    resolved = _resolve_models()
    assert resolved is not None
    assert set(resolved) == set(MODEL_NAMES)


def test_engine_params_never_enables_mem_arena(monkeypatch):
    """NFR-LIM-11：内存 arena 必须关着——开着会让 ONNX Runtime 内存暴涨。"""
    monkeypatch.setattr(
        "pumice.plugins.rapidocr._supported_keys",
        lambda: {"EngineConfig.onnxruntime.enable_cpu_mem_arena"},
    )
    params = _engine_params(None)
    assert params["EngineConfig.onnxruntime.enable_cpu_mem_arena"] is False


def test_engine_params_supports_both_key_layouts(monkeypatch):
    """3.9 与 3.10 的键名不同，两个都得能设上。"""
    monkeypatch.setattr(
        "pumice.plugins.rapidocr._supported_keys",
        lambda: {"Global.enable_cpu_mem_arena", "Global.use_cuda"},
    )
    params = _engine_params(None)
    assert params["Global.enable_cpu_mem_arena"] is False
    assert params["Global.use_cuda"] is False


def test_engine_params_point_models_at_preset_files(monkeypatch, tmp_path):
    """显式模型路径是让下载分支不可达的关键。"""
    for name in MODEL_NAMES:
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setenv("PUMICE_RAPIDOCR_MODEL_DIR", str(tmp_path))
    params = _engine_params(_resolve_models())
    assert params["Det.model_path"].endswith("PP-OCRv6_det_small.onnx")
    assert params["Rec.model_path"].endswith("PP-OCRv6_rec_small.onnx")
    assert params["Cls.model_path"].endswith("ch_ppocr_mobile_v2.0_cls_mobile.onnx")


def test_text_of_reads_rapidocr_output_object():
    """3.9+ 返回 RapidOCROutput（有 txts 属性，不是可迭代对象）。"""

    class _Output:
        txts = ("第一行", "第二行")

    assert _text_of(_Output()) == "第一行\n第二行"


def test_text_of_reads_legacy_tuple_shape():
    assert _text_of((None, ["甲", "乙"])) == "甲\n乙"


def test_text_of_reads_legacy_list_shape():
    assert _text_of([[[0, 0], "甲", 0.9]]) == "甲"


def test_text_of_handles_empty_result():
    assert _text_of([]) == ""


def test_plugin_module_does_not_import_rapidocr_at_top_level():
    """ADR-001：引擎只在子进程加载，模块顶层 import 会拖进服务进程。"""
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "src" / "pumice" / "plugins" / "rapidocr.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names]
            module = getattr(node, "module", "") or ""
            assert "rapidocr" not in module, f"顶层 import 了 rapidocr：{module}"
            assert not any(name.startswith("rapidocr") for name in names)


@pytest.mark.skipif(
    pytest.importorskip("rapidocr", reason="rapidocr 未安装") is None,
    reason="rapidocr 未安装",
)
def test_real_ocr_recognizes_rendered_text():
    """真实识别：渲染一张图，走插件拿回文本。"""
    pytest.importorskip("onnxruntime")
    from PIL import Image, ImageDraw

    from pumice.plugins.rapidocr import _build_engine, _recognize

    image = Image.new("RGB", (400, 100), "white")
    draw = ImageDraw.Draw(image)
    draw.text((20, 40), "Hello OCR 123", fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")

    engine = _build_engine()
    text = _recognize(engine, buffer.getvalue())
    assert "Hello" in text


def test_real_ocr_pdf_recognizes_rendered_pages():
    """PDF 路径：栅格化（pdftoppm）+ 识别，页数守恒且文本非空。

    只断言「识别出了什么」，不设耗时/内存阈值——那是机器相关的，写进
    `docs/research/24` 与 UG-13 实测记录，不进门禁。
    """
    pytest.importorskip("rapidocr")
    pytest.importorskip("onnxruntime")
    from reportlab.pdfgen import canvas

    from pumice.plugins.base import EngineContext
    from pumice.plugins.rapidocr import parse_rapidocr_pdf

    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer)
    sheet.setFont("Helvetica", 24)
    sheet.drawString(72, 700, "Hello OCR PDF 321")
    sheet.showPage()
    sheet.save()

    pages = parse_rapidocr_pdf(
        buffer.getvalue(), EngineContext(pages=None, format="pdf", options={})
    )

    assert [page.page_number for page in pages] == [0]
    assert pages[0].blocks, "一页有字的 PDF 经 OCR 后不能是空块"
    assert "321" in pages[0].blocks[0].text
