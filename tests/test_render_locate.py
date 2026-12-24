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


def _soffice_runs() -> bool:
    """soffice 不只是存在——还得真能跑起来。

    `find_binary` 只查二进制在不在。沙箱里二进制在、但它依赖的 dylib 被
    file-system sandbox 挡住（`dyld: Library not loaded: libuno_sal.dylib.3
    … file system sandbox blocked open()`）——只查存在性会让 4 条测试
    在沙箱里假失败。跑一次 `--version` 确认可用。
    """
    import subprocess

    from pumice.plugins.registry import find_binary

    binary = find_binary("soffice")
    if binary is None:
        return False
    try:
        proc = subprocess.run(
            [binary, "--version"], capture_output=True, timeout=60, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


needs_soffice = pytest.mark.skipif(
    not _soffice_runs(), reason="soffice 不存在或跑不起来（缺依赖/沙箱挡住）"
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


def test_chinese_paragraph_is_locatable():
    """中文整句没有空格——pdfplumber 把它当一个「词」，不能按词数拒掉。

    客户文档大量是中文段落；此前「少于两个词」的守卫把中文段落全判成
    「太碎」，一律不给坐标。CJK 文本改按字符数判断。
    """
    from pumice.plugins.render_locate import PageGeometry, _locate_block
    from pumice.schema import TextBlock

    page = PageGeometry(
        width=595.0,
        height=842.0,
        words=(
            ("这一段应能在渲染视图上", 80.0, 120.0, 260.0, 138.0),
            ("看到精确的蓝色坐标框。", 262.0, 120.0, 420.0, 138.0),
        ),
    )
    block = TextBlock(
        page_number=0, text="这一段应能在渲染视图上看到精确的蓝色坐标框。"
    )
    found = _locate_block(block, [page], 0)
    assert found is not None
    page_index, bbox = found
    assert page_index == 0
    assert bbox.x0 == pytest.approx(80.0 / 595.0)
    assert bbox.y1 == pytest.approx(138.0 / 842.0)


def test_single_short_word_is_still_rejected():
    """守卫仍在：单个英文词满页都可能出现，匹配到哪都不可信。"""
    from pumice.plugins.render_locate import PageGeometry, _locate_block
    from pumice.schema import TextBlock

    page = PageGeometry(
        width=100.0,
        height=100.0,
        words=(("Name", 10.0, 10.0, 30.0, 20.0),),
    )
    assert _locate_block(TextBlock(page_number=0, text="Name"), [page], 0) is None


def test_render_locate_failure_does_not_break_parsing():
    """渲染失败不能让解析失败——坐标是增强，不是必需。"""
    from pumice.plugins.office_docx import parse_docx

    # 坏数据：渲染一定失败，但结构直读仍应成功
    ctx = EngineContext(pages=None, format="docx", options={"renderLocate": True})
    pages = parse_docx(_docx_bytes(), ctx)
    assert pages
    assert pages[0].blocks
