"""结构直读能力回归：PDF 表格/bbox、Office 合并表/隐藏页/批注、安全预算。"""

from __future__ import annotations

import io
import zipfile

import pytest

from pumice.errors import ParseError
from pumice.plugins.office_common import parse_xml_bytes
from pumice.plugins.registry import load_modules
from pumice.router import route


@pytest.fixture(autouse=True)
def _loaded():
    load_modules()


def _text_results(result, page: int | None = None) -> list[str]:
    return [
        block.text
        for block in result.content
        if block.type == "text" and (page is None or block.page_number == page)
    ]


def _tables(result):
    return [block for block in result.content if block.type == "table"]


def test_pdf_table_becomes_html_and_keeps_bbox():
    pytest.importorskip("pdf_inspector")
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import letter

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    pdf.setFont("Helvetica", 10)
    for x1, y1, x2, y2 in (
        (72, 720, 300, 720),
        (72, 700, 300, 700),
        (72, 680, 300, 680),
        (72, 660, 300, 660),
        (72, 660, 72, 720),
        (160, 660, 160, 720),
        (230, 660, 230, 720),
        (300, 660, 300, 720),
    ):
        pdf.line(x1, y1, x2, y2)
    pdf.drawString(80, 705, "Name")
    pdf.drawString(170, 705, "Value")
    pdf.drawString(80, 685, "Alpha")
    pdf.drawString(170, 685, "42")
    pdf.showPage()
    pdf.save()

    outcome = route(buffer.getvalue(), "pdf")

    assert outcome.error is None
    tables = _tables(outcome.result)
    assert len(tables) == 1
    assert "<table>" in tables[0].html
    assert "Name" in tables[0].html and "Alpha" in tables[0].html
    assert "|" not in tables[0].html
    assert tables[0].bbox is not None


def test_pdf_text_bbox_is_normalized_top_left():
    pytest.importorskip("pdf_inspector")
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
    pdf.setFont("Helvetica", 12)
    pdf.drawString(72, 720, "Known text")
    pdf.showPage()
    pdf.save()

    outcome = route(buffer.getvalue(), "pdf")

    text = outcome.result.content[0]
    assert text.type == "text"
    assert text.text == "Known text"
    assert text.bbox is not None
    # x=72/612，基线 720；y 轴翻转后顶部靠近 1-720/792
    assert text.bbox.x0 == pytest.approx(72 / 612, abs=0.01)
    assert text.bbox.y1 == pytest.approx(1 - 720 / 792, abs=0.02)
    assert 0.0 <= text.bbox.x0 < text.bbox.x1 <= 1.0
    assert 0.0 <= text.bbox.y0 < text.bbox.y1 <= 1.0


def test_docx_merged_table_heading_image_and_nested_table(tmp_path):
    from docx import Document
    from PIL import Image

    image = tmp_path / "p.png"
    Image.new("RGB", (8, 8), (255, 0, 0)).save(image)

    document = Document()
    document.add_heading("Heading One", level=1)
    table = document.add_table(rows=3, cols=3)
    values = [["A", "B", "C"], ["D", "E", "F"], ["G", "H", "I"]]
    for r, row in enumerate(values):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(1, 0).merge(table.cell(2, 0))
    nested = table.cell(1, 1).add_table(rows=1, cols=2)
    nested.cell(0, 0).text = "N1"
    nested.cell(0, 1).text = "N2"
    document.add_picture(str(image))
    buffer = io.BytesIO()
    document.save(buffer)

    outcome = route(buffer.getvalue(), "docx")

    assert outcome.error is None
    result = outcome.result
    tables = _tables(result)
    assert len(tables) == 1
    html = tables[0].html
    assert 'colspan="2"' in html
    assert 'rowspan="2"' in html
    assert "N1 | N2" in html
    meta = result.extra["pumice__blocks"]
    assert meta[0]["kind"] == "heading"
    assert meta[0]["heading_level"] == 1
    images = [block for block in result.content if block.type == "image"]
    assert len(images) == 1
    assert images[0].image_id and images[0].image_id.startswith("sha256:")
    assert str(tmp_path) not in result.model_dump_json()


def test_pptx_group_table_notes_hidden_slide_and_chart():
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    group = slide.shapes.add_group_shape()
    textbox = group.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
    textbox.text = "Grouped"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "H1"
    table.cell(0, 1).text = "H2"
    table.cell(1, 0).text = "v1"
    table.cell(1, 1).text = "v2"
    table.cell(0, 0).merge(table.cell(0, 1))
    slide.notes_slide.notes_text_frame.text = "speaker notes"
    chart_data = CategoryChartData()
    chart_data.categories = ["A", "B"]
    chart_data.add_series("S1", (1, 2))
    slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(6),
        Inches(1),
        Inches(3),
        Inches(2),
        chart_data,
    )

    hidden = presentation.slides.add_slide(presentation.slide_layouts[6])
    hidden._element.set("show", "0")
    hidden.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1)).text = "hidden"
    buffer = io.BytesIO()
    presentation.save(buffer)

    outcome = route(buffer.getvalue(), "pptx")

    assert outcome.error is None
    result = outcome.result
    grouped = [block for block in result.content if block.type == "text" and block.text == "Grouped"]
    assert grouped
    assert getattr(grouped[0], "text", "") == "Grouped"
    bbox = grouped[0].bbox
    assert bbox is not None
    assert bbox.x0 == pytest.approx(0.1, abs=0.01)
    assert bbox.y0 == pytest.approx(1 / 7.5, abs=0.01)
    tables = _tables(result)
    assert tables and 'colspan="2"' in tables[0].html
    assert "speaker notes" in _text_results(result, 0)
    assert any("categories: A, B" in text and "S1: 1.0, 2.0" in text for text in _text_results(result, 0))
    assert result.extra["engine__pptx"]["hidden_slides"] == [1]
    assert "pptx_hidden_slide:1" in result.diagnostics.warnings
    assert any(block.page_number == 1 and block.type == "text" for block in result.content)


def test_xlsx_merged_hidden_formula_comment_and_hyperlink():
    from openpyxl import Workbook
    from openpyxl.comments import Comment

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Data"
    sheet["A1"] = "Name"
    sheet["B1"] = "Value"
    sheet["A2"] = "x"
    sheet["B2"] = 10
    sheet["B3"] = "=SUM(B2:B2)"
    sheet["B2"].comment = Comment("note text", "alice")
    sheet["A2"].hyperlink = "https://example.com"
    sheet.merge_cells("A4:B5")
    sheet["A4"] = "merged"
    hidden = workbook.create_sheet("Hidden")
    hidden["A1"] = "secret"
    hidden.sheet_state = "hidden"
    buffer = io.BytesIO()
    workbook.save(buffer)

    outcome = route(buffer.getvalue(), "xlsx")

    assert outcome.error is None
    result = outcome.result
    tables = _tables(result)
    assert tables and 'rowspan="2"' in tables[0].html and 'colspan="2"' in tables[0].html
    sheets = result.extra["pumice__sheets"]
    assert [item["hidden"] for item in sheets] == [False, True]
    fine = sheets[0]["fine"]
    assert fine["formulas"]["B3"] == "SUM(B2:B2)"
    assert fine["comments"] == [{"ref": "B2", "author": "alice", "text": "note text"}]
    assert fine["hyperlinks"][0]["target"] == "https://example.com"
    assert "xlsx_hidden_sheet:Hidden" in result.diagnostics.warnings


def test_xlsx_declared_dimension_limit_rejects_ghost_range():
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet["A1"] = "x"
    buffer = io.BytesIO()
    workbook.save(buffer)

    parts: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
        for info in archive.infolist():
            data = archive.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                data = data.replace(
                    b'<dimension ref="A1:A1"',
                    b'<dimension ref="A1:XFD1048576"',
                    1,
                )
            parts[info.filename] = data
    crafted = io.BytesIO()
    with zipfile.ZipFile(crafted, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)

    outcome = route(crafted.getvalue(), "xlsx")
    assert outcome.error is not None
    assert outcome.error.code == "too_large"


def test_docx_entity_declaration_is_rejected_before_parser():
    from docx import Document

    document = Document()
    document.add_paragraph("hello")
    buffer = io.BytesIO()
    document.save(buffer)

    crafted = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as source, zipfile.ZipFile(crafted, "w") as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "word/document.xml":
                data = data.replace(
                    b"<w:document",
                    b'<!DOCTYPE x [<!ENTITY a "b">]><w:document',
                    1,
                )
            target.writestr(info.filename, data)

    outcome = route(crafted.getvalue(), "docx")
    assert outcome.error is not None
    assert outcome.error.code == "corrupt"
    assert "parser" not in outcome.error.message.lower()


def test_xml_depth_budget_rejects_deep_nesting():
    raw = b"<root>" + b"<a>" * 120 + b"x" + b"</a>" * 120 + b"</root>"
    with pytest.raises(ParseError) as excinfo:
        parse_xml_bytes(raw)
    assert excinfo.value.code == "corrupt"
