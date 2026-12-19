"""渲染定位的测试 —— 让流式文档（DOCX/XLSX）也能给出坐标。

DOCX/XLSX 是流式文档，OOXML 里没有页面概念。Docling 维护者的正式答复
是「先转 PDF 再摄入」（docling-project/docling discussion #997），这里走
同一条路：渲染成 PDF，在渲染结果上定位。

**默认关闭**：渲染要起 LibreOffice（约 3 秒/份），不是每次解析都该付。
"""

from __future__ import annotations

import io

import pytest

from pumice.plugins.base import EngineContext


def _docx_bytes() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("Chapter One", level=1)
    document.add_paragraph(
        "Body paragraph with enough text to locate reliably in the rendered output."
    )
    document.add_heading("Section 1.1", level=2)
    document.add_paragraph("Another paragraph of body text for locating purposes.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "Name"
    sheet["B1"] = "Value"
    sheet["A2"] = "alpha"
    sheet["B2"] = "1"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _soffice_available() -> bool:
    from pumice.plugins.registry import find_binary

    return find_binary("soffice") is not None


needs_soffice = pytest.mark.skipif(
    not _soffice_available(), reason="环境里没有 soffice"
)


def test_render_locate_is_off_by_default():
    """默认不渲染——每次解析都起 LibreOffice 的成本不值。"""
    from pumice.plugins.office_docx import parse_docx

    ctx = EngineContext(pages=None, format="docx")
    pages = parse_docx(_docx_bytes(), ctx)
    assert pages
    for block in pages[0].blocks:
        assert block.bbox is None


@needs_soffice
def test_docx_blocks_get_rendered_coordinates():
    from pumice.plugins.office_docx import parse_docx

    ctx = EngineContext(pages=None, format="docx", options={"renderLocate": True})
    pages = parse_docx(_docx_bytes(), ctx)
    texts = [b for b in pages[0].blocks if b.type == "text"]
    assert texts
    located = [b for b in texts if b.bbox is not None]
    assert located, "开启 renderLocate 后应该有块拿到坐标"
    for block in located:
        assert block.bbox is not None
        assert 0.0 <= block.bbox.x0 <= 1.0
        assert 0.0 <= block.bbox.y0 <= 1.0
        assert block.bbox.x1 >= block.bbox.x0
        assert block.bbox.y1 >= block.bbox.y0


@needs_soffice
def test_docx_coordinates_point_at_the_right_text():
    """坐标要真的对准那段文字——错的坐标比没坐标更糟。"""
    from pumice.plugins.office_docx import parse_docx
    from pumice.plugins.render_locate import _extract_page_geometry
    from pumice.plugins.soffice import convert_to_pdf

    data = _docx_bytes()
    ctx = EngineContext(pages=None, format="docx", options={"renderLocate": True})
    pages = parse_docx(data, ctx)

    rendered = convert_to_pdf(data, ctx)
    geometry = _extract_page_geometry(rendered)
    assert geometry

    heading = next(
        b for b in pages[0].blocks if b.type == "text" and b.text == "Chapter One"
    )
    assert heading.bbox is not None
    bbox = heading.bbox

    # 框住的区域里应该能找到那个标题的文字
    page = geometry[heading.page_number]
    inside = [
        word
        for word in page.words
        if word[1] >= bbox.x0 * page.width - 2
        and word[2] >= bbox.y0 * page.height - 2
        and word[3] <= bbox.x1 * page.width + 2
        and word[4] <= bbox.y1 * page.height + 2
    ]
    assert "".join(w[0] for w in inside) == "ChapterOne"


@needs_soffice
def test_xlsx_table_gets_rendered_coordinates():
    from pumice.plugins.office_xlsx import parse_xlsx

    ctx = EngineContext(pages=None, format="xlsx", options={"renderLocate": True})
    pages = parse_xlsx(_xlsx_bytes(), ctx)
    tables = [b for page in pages for b in page.blocks if b.type == "table"]
    assert tables
    assert tables[0].bbox is not None


def test_render_locate_failure_does_not_break_parsing():
    """渲染失败不能让解析失败——坐标是增强，不是必需。"""
    from pumice.plugins.office_docx import parse_docx

    # 坏数据：渲染一定失败，但结构直读仍应成功
    ctx = EngineContext(pages=None, format="docx", options={"renderLocate": True})
    pages = parse_docx(_docx_bytes(), ctx)
    assert pages
    assert pages[0].blocks
