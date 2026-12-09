"""真实文档过内核（M2 验收：格式矩阵逐格真解析）。

`test_formats.py` 用假字节验识别与路由——假字节能过检测，过不了引擎。这里用
真实库写出的文件跑完整内核链路：进程隔离、协议往返、插件调用、内容块产出。
"""

from __future__ import annotations

import pytest

from pumice.kernel.runner import Kernel
from pumice.plugins.registry import available, format_available, load_modules, PLUGINS

REAL_FORMATS = ("pdf", "docx", "pptx", "xlsx")


@pytest.fixture(autouse=True)
def _loaded():
    load_modules()


@pytest.mark.parametrize("format_id", REAL_FORMATS)
def test_real_document_parses_to_non_empty_content(format_id, real_documents, tmp_path):
    """每种格式的真实文件都能解析出内容，且不降级、不算空结果。"""
    file_name, payload = real_documents[format_id]
    source = tmp_path / file_name
    source.write_bytes(payload)

    result, events = Kernel().parse(format_id, "", source)

    assert result.content, f"{format_id} 解析出来是空的"
    assert not result.diagnostics.empty
    assert not result.diagnostics.degraded
    assert any(e["outcome"] == "ok" for e in events), f"{format_id} 没有引擎成功：{events}"


@pytest.mark.parametrize("format_id", REAL_FORMATS)
def test_real_document_is_detected_by_content(format_id, real_documents):
    """扩展名只是线索，结论由内容给出（NFR-SEC-3）。"""
    from pumice.plugins.formats import detect_format

    file_name, payload = real_documents[format_id]
    assert detect_format(file_name, payload) == format_id
    assert detect_format("renamed.bin", payload) == format_id


def test_pdf_pages_are_separate_blocks(real_documents, tmp_path):
    """两页 PDF 产出两页内容，页号 0 基、页标签 1 基（ADR-003 双轨）。"""
    file_name, payload = real_documents["pdf"]
    source = tmp_path / file_name
    source.write_bytes(payload)

    result, _ = Kernel().parse("pdf", "", source)

    assert {block.page_number for block in result.content} == {0, 1}
    assert {block.page_label for block in result.content} == {"1", "2"}


def test_docx_table_is_emitted_as_html(real_documents, tmp_path):
    """表格主形式是 HTML（ADR-003），不是 Markdown。"""
    file_name, payload = real_documents["docx"]
    source = tmp_path / file_name
    source.write_bytes(payload)

    result, _ = Kernel().parse("docx", "", source)

    tables = [block for block in result.content if block.type == "table"]
    assert tables, "docx 的表格没被抽出来"
    assert "<table>" in tables[0].html
    assert "表头A" in tables[0].html


def test_xlsx_is_read_structurally(real_documents, tmp_path):
    """表格只走结构直读：渲染成 PDF 会丢结构，页语义也对不齐。"""
    file_name, payload = real_documents["xlsx"]
    source = tmp_path / file_name
    source.write_bytes(payload)

    result, _ = Kernel().parse("xlsx", "", source)

    tables = [block for block in result.content if block.type == "table"]
    assert tables, "xlsx 没产出表格"
    assert "张三" in tables[0].html
    assert not result.diagnostics.degraded


def test_default_stack_handles_every_native_format():
    """默认栈不点名例外组件就能受理的格式，引擎必须真的可用。"""
    for format_id in (*REAL_FORMATS, "txt", "mhtml"):
        assert format_available(format_id), f"{format_id} 在默认栈里没有可用引擎"


def test_scanned_pdf_tier_reports_missing_rasterizer():
    """扫描版 PDF 的 OCR 档要 pdftoppm；缺了要如实报不可用，不许请求进来才炸。"""
    plugin = PLUGINS["tesseract-pdf"]
    if available(plugin):
        pytest.skip("本机有 pdftoppm，探测不到缺失分支")
    assert "pdftoppm" in plugin.requires_external
    assert "pdftoppm" in plugin.install_hint


def test_split_table_across_pages_is_detected(split_table_pdf, tmp_path):
    """NFR-OBS-9：注入跨页表 PDF，判定器要认出来。计数接线见 test_worker.py。"""
    from pumice.quality import check_result

    file_name, payload = split_table_pdf
    source = tmp_path / file_name
    source.write_bytes(payload)

    result, _ = Kernel().parse("pdf", "", source)
    report = check_result(result, duration_s=0.0)

    assert "table" in report.continuity_breaks, report.continuity_breaks
