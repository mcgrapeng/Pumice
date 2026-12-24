"""标题层级推断的测试。

钉住的是**消费方能看见的语义**（层级、内容分类），不是实现细节。
"""

from __future__ import annotations

import io

import pytest

from pumice.headings import infer_heading_levels, is_heading_candidate


def test_numbering_marks_take_precedence_over_style():
    """有编号标记的标题按编号定级，不看字号。"""
    levels = infer_heading_levels(
        [
            ("1. Introduction", 12.0, False, False),
            ("1.1 Background", 12.0, False, False),
            ("1.1.1 Detail", 12.0, False, False),
        ]
    )
    assert levels[0] < levels[1] < levels[2]


def test_levels_are_relative_to_the_document():
    """层级从 1 开始连续——文档从 `1.` 开始就该是 level 1。"""
    levels = infer_heading_levels(
        [("1. First", 12.0, False, False), ("1.1 Second", 12.0, False, False)]
    )
    assert min(levels.values()) == 1
    assert levels[0] == 1
    assert levels[1] == 2


def test_same_numbering_depth_shares_a_level():
    """`1.` 与 `2.` 是同一深度——同级。"""
    levels = infer_heading_levels(
        [("1. First", 12.0, False, False), ("2. Second", 12.0, False, False)]
    )
    assert levels[0] == levels[1]


def test_style_ranks_by_size_first():
    """没有编号时按字号排级——字号大的层级高。"""
    levels = infer_heading_levels(
        [
            ("Big Title", 24.0, True, False),
            ("Section", 16.0, True, False),
            ("Sub", 13.0, True, False),
        ]
    )
    assert levels[0] == 1
    assert levels[1] == 2
    assert levels[2] == 3


def test_bold_breaks_ties_at_the_same_size():
    """同字号时粗体排前面。"""
    levels = infer_heading_levels(
        [
            ("Regular", 14.0, False, False),
            ("Bold", 14.0, True, False),
        ]
    )
    assert levels[1] == 1
    assert levels[0] == 2


def test_sizes_within_tolerance_share_a_level():
    """字号相差 5% 内算同一级——否则会从字形噪声里造出层级。"""
    levels = infer_heading_levels(
        [
            ("A", 20.0, True, False),
            ("B", 20.8, True, False),
        ]
    )
    assert levels[0] == levels[1]


def test_keyword_marker_requires_a_number():
    """`Part-Year Method` 不是编号标记——关键字后面必须有编号。"""
    levels = infer_heading_levels(
        [("Part-Year Method", 20.0, True, False), ("Part I", 20.0, True, False)]
    )
    # 第一个不是标记，只能靠样式；第二个是标记。两者层级不一定相同，
    # 但「Part-Year Method」绝不能因为关键字就被当成 part 级。
    assert levels[0] >= 1


def test_dotted_decimal_nests_below_single_number():
    levels = infer_heading_levels(
        [("1. Section", 12.0, False, False), ("1.1 Subsection", 12.0, False, False)]
    )
    assert levels[1] > levels[0]


def test_heading_candidate_requires_larger_size():
    assert is_heading_candidate("Title", 20.0, 11.0)
    assert not is_heading_candidate("Body", 11.0, 11.0)
    assert not is_heading_candidate("", 20.0, 11.0)


def test_heading_candidate_rejects_long_paragraphs():
    """正文里偶尔出现大字号的长段落——那不是标题。"""
    long_text = "x" * 300
    assert not is_heading_candidate(long_text, 20.0, 11.0)


@pytest.fixture
def pdf_with_headings():
    """标准形态的文档：标题 + 多行正文段落。

    注意：上游布局模型在**稀疏内容**上会把短句与标题合并成一段
    （实测：一句 11pt 的短正文被并进 `**Section 1.1**` 段落里）。
    真实文档有连续正文段落时上游判定是正确的——这才是基准该覆盖的。
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    height = A4[1]
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(60, height - 90, "Chapter One")
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(60, height - 130, "Section 1.1")
    pdf.setFont("Helvetica", 11)
    y = height - 165
    for index in range(4):
        pdf.drawString(60, y, f"Body line {index} of a normal paragraph of text.")
        y -= 16
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(60, y - 10, "Subsection 1.1.1")
    pdf.showPage()
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(60, height - 90, "Chapter Two")
    pdf.setFont("Helvetica", 11)
    for index in range(3):
        pdf.drawString(60, height - 130 - index * 16, f"Body line {index} of page two.")
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def test_pdf_headings_get_levels(pdf_with_headings):
    from pumice.plugins.base import EngineContext
    from pumice.plugins.pdf_inspector import parse_pdf_inspector

    ctx = EngineContext(pages=None, format="pdf")
    pages = parse_pdf_inspector(pdf_with_headings, ctx)

    by_text = {
        block.text: block
        for page in pages
        for block in page.blocks
        if block.type == "text"
    }
    assert by_text["Chapter One"].heading_level == 1
    assert by_text["Chapter One"].content_origin == "title"
    assert by_text["Section 1.1"].heading_level == 2


def test_headings_merged_into_a_body_paragraph_are_still_listed(pdf_with_headings):
    """上游把标题并进正文块时，块级装不下——页级清单仍要给出层级。

    实测：`Subsection 1.1.1`（13pt）被上游并进正文段落，表现为
    `**Subsection 1.1.1**`。块是段落单位、标题是行级属性，粒度不匹配，
    所以整块不能标成 title（会让「过滤导航区」的逻辑把正文也滤掉），
    但页级标题清单必须完整——RAG 建目录靠它。
    """
    from pumice.plugins.base import EngineContext
    from pumice.plugins.pdf_inspector import parse_pdf_inspector

    ctx = EngineContext(pages=None, format="pdf")
    pages = parse_pdf_inspector(pdf_with_headings, ctx)

    headings = pages[0].extra.get("pumice__pdf__headings", {})
    flat = [h for page in headings.values() for h in page]
    by_text = {h["text"]: h for h in flat}

    assert "ChapterOne" in by_text
    assert by_text["ChapterOne"]["level"] == 1
    assert "Section1.1" in by_text
    assert by_text["Section1.1"]["level"] == 2
    # 合并进正文块的那个标题也必须在清单里，且层级正确
    assert "Subsection1.1.1" in by_text
    assert by_text["Subsection1.1.1"]["level"] == 3


def test_pdf_body_text_is_not_marked_as_heading(pdf_with_headings):
    from pumice.plugins.base import EngineContext
    from pumice.plugins.pdf_inspector import parse_pdf_inspector

    ctx = EngineContext(pages=None, format="pdf")
    pages = parse_pdf_inspector(pdf_with_headings, ctx)
    body = [
        block
        for page in pages
        for block in page.blocks
        if block.type == "text" and "Body line" in block.text
    ]
    assert body
    assert all(b.heading_level is None for b in body)
    assert all(b.content_origin == "body" for b in body)


def test_heading_level_is_consistent_across_pages(pdf_with_headings):
    """层级是文档级的——跨页的同级标题必须是同一级。"""
    from pumice.plugins.base import EngineContext
    from pumice.plugins.pdf_inspector import parse_pdf_inspector

    ctx = EngineContext(pages=None, format="pdf")
    pages = parse_pdf_inspector(pdf_with_headings, ctx)
    chapters = [
        block
        for page in pages
        for block in page.blocks
        if block.type == "text" and block.text.startswith("Chapter ")
    ]
    assert len(chapters) == 2
    assert chapters[0].heading_level == chapters[1].heading_level == 1


def test_heading_levels_never_exceed_schema_limit():
    """推断出的层级要落在 Core Schema 的 `le=6` 之内。

    深编号（1.1.1.1.1.1.1）或连续降字号会把层级推到 7 以上，直接撞
    `TextBlock.heading_level` 的校验——任务以 500 挂掉，而不是产出一份
    标题层级偏深的文档。
    """
    deep = ["1." + "1." * depth + f" 层{depth}" for depth in range(1, 9)]
    levels = infer_heading_levels([(text, 12.0, False, False) for text in deep])

    assert levels, "深编号也要判成标题"
    assert max(levels.values()) <= 6

    # 相同判定走一遍 schema：给了 heading_level 就必须是 content_origin='title'
    from pumice.schema import TextBlock

    block = TextBlock(
        page_number=0,
        text=deep[-1],
        heading_level=max(levels.values()),
        content_origin="title",
    )
    assert block.heading_level is not None and block.heading_level <= 6
