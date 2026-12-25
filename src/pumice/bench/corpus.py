"""基准语料生成：自造可再分发的 gold corpus（UG-12）。

语料全部由本模块用标准库与已声明依赖现场生成，不落盘第三方文档，
因此没有再分发许可风险。每份样本自带一份期望清单（gold），评测时按
分格式指标比对。

样本覆盖各格式的能力边界，而不是「一个正常文档」：

- PDF：多栏、简单表、跨页表、无文本页（触发逐页升档）、文档页标签（`/PageLabels`）。
- DOCX：合并单元格、嵌套表、脚注、批注、超链接、图片。
- PPTX：group 坐标、合并表、notes、隐藏页、图表。
- XLSX：合并区、公式、批注、隐藏 sheet、超链接。

生成过程确定性：同一份代码在任何机器上产出同一批字节，便于对比新旧实现。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

# 语料里出现的固定文本，作为文本召回的锚点
SENTINEL = "PUMICE-BENCH-SENTINEL"

SAMPLES: tuple[str, ...] = (
    "pdf_columns",
    "pdf_table",
    "pdf_cross_page_table",
    "pdf_blank_page",
    "pdf_page_labels",
    "docx_merged_table",
    "docx_nested_and_notes",
    "pptx_group_and_table",
    "pptx_notes_hidden",
    "xlsx_merged",
    "xlsx_formula_hidden",
    "markdown_structure",
)


@dataclass(frozen=True)
class Sample:
    """一份基准样本：字节、格式 id 与 gold 期望。"""

    name: str
    format_id: str
    data: bytes
    gold: dict[str, Any] = field(default_factory=dict)


def build_all() -> list[Sample]:
    """生成全部样本。依赖缺失时抛 ImportError，由调用方决定是否跳过。"""
    samples: list[Sample] = []
    samples.extend(_pdf_samples())
    samples.extend(_docx_samples())
    samples.extend(_pptx_samples())
    samples.extend(_xlsx_samples())
    samples.extend(_markdown_samples())
    return samples


#: 性能语料的规模（对齐 NFR-PERF 的场景描述）
PERF_PDF_PAGES = 10
PERF_DOCX_PAGES = 50
PERF_PPTX_SLIDES = 100
PERF_XLSX_ROWS = 100_000
PERF_XLSX_COLS = 20
# 扫描件 PDF：NFR-PERF-2 的口径是 10 页、CPU OCR、P95 < 20s
PERF_SCAN_PAGES = 10
# 栅格化分辨率。OCR 的耗时几乎线性于像素量，150 DPI 是常规扫描档
# （300 DPI 的像素量是 4 倍，会把基准拉长到不可用于日常回归）。
PERF_SCAN_DPI = 150


def build_perf_samples() -> list[Sample]:
    """按 NFR-PERF 的场景规模生成语料（页数/行数对齐需求描述）。

    与 `build_all()` 分开：质量语料是「一页覆盖一个能力边界」，性能语料是
    「按目标规模铺量」。混在一起会让质量基准变慢，也会让性能基准的样本
    规模对不上需求。
    """
    samples: list[Sample] = []
    samples.extend(_perf_pdf_sample())
    samples.extend(_perf_scan_sample())
    samples.extend(_perf_docx_sample())
    samples.extend(_perf_pptx_sample())
    samples.extend(_perf_xlsx_sample())
    return samples


def _perf_pdf_sample() -> list[Sample]:
    """10 页文本层 PDF（NFR-PERF-1）。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = _BytesSink()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    pdf.setFont("Helvetica", 11)
    for page in range(PERF_PDF_PAGES):
        pdf.drawString(60, height - 80, f"PERF-PDF page {page + 1} {SENTINEL}")
        for line in range(40):
            pdf.drawString(
                60,
                height - 120 - line * 16,
                f"page {page + 1} line {line} body text for latency measurement",
            )
        pdf.showPage()
    pdf.save()
    return [
        Sample(
            "perf_pdf_10p",
            "pdf",
            buffer.getvalue(),
            {"min_pages": PERF_PDF_PAGES},
        )
    ]


def _perf_scan_sample() -> list[Sample]:
    """10 页扫描件 PDF（NFR-PERF-2）。

    真正的扫描件：页面是位图，没有文本层 —— PDF 快速路径（pdf-inspector）
    取不到文字，必须升档到 OCR 档。基准测的就是这条 CPU OCR 路径。

    生成方式：先用 Pillow 画出页面文字再存成图片，逐页嵌进 PDF。图片
    用 JPEG 压缩，贴近真实扫描件（PNG 无损会让文件大得不真实）。
    """
    from PIL import Image, ImageDraw

    scale = PERF_SCAN_DPI / 72
    width = int(595 * scale)
    height = int(841 * scale)
    font = _load_scan_font(int(28 * scale))
    small = _load_scan_font(int(18 * scale))
    images: list[bytes] = []
    for page in range(PERF_SCAN_PAGES):
        image = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(image)
        draw.text((int(60 * scale), int(70 * scale)), f"PERF-SCAN page {page + 1}", font=font, fill="black")
        for line in range(40):
            draw.text(
                (int(60 * scale), int(120 * scale + line * 26 * scale)),
                f"page {page + 1} line {line} scanned body text",
                font=small,
                fill="black",
            )
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=70)
        images.append(buffer.getvalue())

    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(595, 841))
    for image_bytes in images:
        pdf.drawImage(ImageReader(BytesIO(image_bytes)), 0, 0, width=595, height=841)
        pdf.showPage()
    pdf.save()
    return [
        Sample(
            "perf_scan_10p",
            "pdf",
            output.getvalue(),
            {"min_pages": PERF_SCAN_PAGES, "ocr_required": True},
        )
    ]


def _load_scan_font(size: int) -> Any:
    """取一个能画中文的 TrueType 字体；找不到就退到 Pillow 默认位图字体。

    退到默认字体是刻意的：默认位图字体画不出中文，但样本仍然是真扫描件
    （页面依然只有像素没有文本层），OCR 路径照样会被触发 —— 测的仍然是
    「无文本层 PDF 走 CPU OCR」这条链路，不是「中文识别率」。
    """
    from PIL import ImageFont

    candidates = (
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _perf_docx_sample() -> list[Sample]:
    """50 页 DOCX（NFR-PERF-3）。"""
    from docx import Document

    document = Document()
    for page in range(PERF_DOCX_PAGES):
        document.add_paragraph(f"PERF-DOCX page {page + 1} {SENTINEL}")
        for line in range(20):
            document.add_paragraph(f"page {page + 1} line {line} body text for latency measurement")
    buffer = _BytesSink()
    document.save(buffer)
    return [
        Sample(
            "perf_docx_50p",
            "docx",
            buffer.getvalue(),
            {"min_pages": 1},
        )
    ]


def _perf_pptx_sample() -> list[Sample]:
    """100 页 PPTX（NFR-PERF-5）。"""
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    blank = presentation.slide_layouts[6]
    for slide in range(PERF_PPTX_SLIDES):
        page = presentation.slides.add_slide(blank)
        box = page.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(0.6))
        box.text_frame.text = f"PERF-PPTX slide {slide + 1} {SENTINEL}"
        for line in range(12):
            text = page.shapes.add_textbox(Inches(1), Inches(2 + line * 0.3), Inches(6), Inches(0.3))
            text.text_frame.text = f"slide {slide + 1} line {line} body text"
    buffer = _BytesSink()
    presentation.save(buffer)
    return [
        Sample(
            "perf_pptx_100s",
            "pptx",
            buffer.getvalue(),
            {"min_pages": PERF_PPTX_SLIDES},
        )
    ]


def _perf_xlsx_sample() -> list[Sample]:
    """10 万行 × 20 列 XLSX（NFR-PERF-4）。

    用 write_only 模式，否则生成 200 万个单元格要吃掉几个 GB 内存——
    那是语料生成的开销，不是解析的开销。
    """
    from openpyxl import Workbook

    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("perf")
    for row in range(PERF_XLSX_ROWS):
        sheet.append([f"r{row}c{col}" for col in range(PERF_XLSX_COLS)])
    buffer = _BytesSink()
    workbook.save(buffer)
    return [
        Sample(
            "perf_xlsx_100kx20",
            "xlsx",
            buffer.getvalue(),
            {"min_pages": 1},
        )
    ]


def write_corpus(directory: Path) -> list[Path]:
    """把语料写到磁盘，返回写出的文件路径清单。"""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for sample in build_all():
        path = directory / f"{sample.name}.{sample.format_id}"
        path.write_bytes(sample.data)
        written.append(path)
    return written


def write_gold(directory: Path) -> Path:
    """写出 gold 期望清单（机器可读）。"""
    directory.mkdir(parents=True, exist_ok=True)
    gold = {sample.name: {"format_id": sample.format_id, **sample.gold} for sample in build_all()}
    path = directory / "gold.json"
    path.write_text(json.dumps(gold, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# --- PDF ---------------------------------------------------------------


def _pdf_samples() -> list[Sample]:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    out: list[Sample] = []

    # 多栏：左右两栏各一串锚点文本，检查阅读顺序与分栏不串行。
    #
    # 每栏 20 行、行距 12pt、行文足够长——pdf-inspector 的栏检测（以及它按栏
    # 重排阅读顺序）只在「每栏有多行、行宽占过半页」时才触发。原来的 6 行
    # 短锚点样本触发不了栏检测，左右两栏的同一基线被合并成一行，于是基准
    # 量到的所谓「阅读顺序」其实是退化结果（research/16 §2.2 实跑证据）。
    buffer = _BytesSink()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    # 字号 8：字号 ≥10 时两栏的文本行会贴到栏间，pdf-inspector 不再判定为多栏
    # （实测 10/9 都判不出，8 才稳定触发 pages_with_columns）。
    pdf.setFont("Helvetica", 8)
    for index in range(20):
        pdf.drawString(
            50,
            height - 90 - index * 12,
            f"LEFT-{index}-{SENTINEL} left column body text line {index}",
        )
    for index in range(20):
        pdf.drawString(
            width / 2 + 20,
            height - 90 - index * 12,
            f"RIGHT-{index}-{SENTINEL} right column body text {index}",
        )
    pdf.showPage()
    pdf.save()
    out.append(
        Sample(
            "pdf_columns",
            "pdf",
            buffer.getvalue(),
            {
                "text_contains": [f"LEFT-{i}-{SENTINEL}" for i in range(20)]
                + [f"RIGHT-{i}-{SENTINEL}" for i in range(20)],
                # 阅读顺序：先整栏左侧，再整栏右侧（逐行交错是错的）
                "order": [f"LEFT-{i}-{SENTINEL}" for i in range(20)]
                + [f"RIGHT-{i}-{SENTINEL}" for i in range(20)],
                # 顺序由引擎决定：Pumice 侧没有阅读顺序重排（pdf_blocks 按
                # Markdown 行序建块），这条 gold 衡量的是 pdf-inspector 的栏
                # 检测是否生效。换引擎（MinerU / pdf-text）后这条不再是
                # Pumice 的能力承诺，bench 只记不判（见 runner.evaluate_sample）。
                "order_engines": ["pdf-inspector"],
                "min_pages": 1,
                "expect_tables": 0,
            },
        )
    )

    # 简单表：两列三行，检查 TableBlock.html
    # 用 ASCII 标签：reportlab 默认字体（Helvetica）没有中文字形，
    # 中文会渲染成黑块，那是语料缺陷不是解析缺陷。
    buffer = _BytesSink()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setFont("Helvetica", 11)
    rows = [["NAME", "VALUE"], ["alpha", "1"], ["beta", "2"]]
    top = A4[1] - 120
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            pdf.drawString(80 + c * 140, top - r * 24, cell)
    pdf.showPage()
    pdf.save()
    out.append(
        Sample(
            "pdf_table",
            "pdf",
            buffer.getvalue(),
            {
                "text_contains": ["NAME", "VALUE", "alpha", "beta"],
                "min_pages": 1,
                "expect_tables": 1,
                "table_contains": ["<table", "NAME", "alpha"],
                # 坐标保真度：按绘制几何换算的期望区域（不是抄实测值），
                # IoU 掉下去说明块的分界飘了——文本召回仍然会是 1。
                # 几何换算：首行基线距页顶 120pt，末行基线 168pt；字高 11pt，
                # 最右单元格（VALUE，220pt 起、宽 36pt）右缘约 256pt。
                "bbox_expected": {
                    "NAME": [
                        80 / A4[0],
                        (120 - 11) / A4[1],
                        256 / A4[0],
                        (168 + 4) / A4[1],
                    ]
                },
                "bbox_iou_min": 0.8,
                "table_structure": (
                    "<table><tr><td>NAME</td><td>VALUE</td></tr>"
                    "<tr><td>alpha</td><td>1</td></tr>"
                    "<tr><td>beta</td><td>2</td></tr></table>"
                ),
            },
        )
    )

    # 跨页表：同一张表被页边界切开，行号连续。
    #
    # 之前的样本只有一页一串行文本，名字却叫「跨页表」、`expect_tables`
    # 还写 0——实际只测了「40 行文本都在」（research/16 §2.2 抓到的名不副实）。
    # 现在真做成两列× 两页的表：第一页表头 + 20 行，第二页重表头 + 后 20 行。
    buffer = _BytesSink()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setFont("Helvetica", 11)
    top = A4[1] - 120
    for page_start in (0, 20):
        rows = [["ID", "NAME"]] + [
            [f"{index:03d}", f"ROW-{index}"]
            for index in range(page_start, page_start + 20)
        ]
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                pdf.drawString(80 + c * 140, top - r * 18, cell)
        pdf.showPage()
    pdf.save()
    out.append(
        Sample(
            "pdf_cross_page_table",
            "pdf",
            buffer.getvalue(),
            {
                "text_contains": ["000", "039", "ROW-39"],
                "min_pages": 2,
                # 第一页的表格被识别成 TableBlock；第二页目前是文本块
                # （pdf-inspector 不把跨页的续表拼成一张表，也不单独认出它）。
                # 这是诚实记录而不是「期望 0 张表」：期望 0 等于没有断言。
                "expect_tables": 1,
                "table_contains": ["ID", "NAME", "ROW-0"],
            },
        )
    )

    # 无文本页：第一页有字，第二页空白，检查逐页升档而非整文件降级
    buffer = _BytesSink()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setFont("Helvetica", 12)
    pdf.drawString(72, A4[1] - 100, f"page-one {SENTINEL}")
    pdf.showPage()
    pdf.showPage()
    pdf.save()
    out.append(
        Sample(
            "pdf_blank_page",
            "pdf",
            buffer.getvalue(),
            {
                "text_contains": [f"page-one {SENTINEL}"],
                # 空白页不产块（升档交给 OCR），页数不能从块的 page_number 推；
                # 用「未填充页标记」断言升档确实发生。
                "min_pages": 0,
                "expect_tables": 0,
                "expect_degraded": True,
                "warnings_contain": ["page_unfilled:1"],
            },
        )
    )

    # 文档页标签：前言用罗马数字（i..iv）、正文从小数 1 重排。
    # gold `page_label_expected` 断言「块内的页标签跟文档走」，不是恒等于页序
    # ——此前恒为 `str(page_number + 1)`，消费方按标签引用页码全部对不上。
    buffer = _BytesSink()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setFont("Helvetica", 12)
    for index in range(6):
        pdf.drawString(72, A4[1] - 100, f"PAGE-LABEL-{index + 1} {SENTINEL}")
        pdf.showPage()
    pdf.save()

    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject

    writer = PdfWriter(clone_from=PdfReader(BytesIO(buffer.getvalue())))
    nums = ArrayObject()
    for page_index, entry in (
        (0, {"/S": NameObject("/r")}),
        (4, {"/S": NameObject("/D"), "/St": NumberObject(1)}),
    ):
        nums.append(NumberObject(page_index))
        nums.append(DictionaryObject({NameObject(k): v for k, v in entry.items()}))
    writer._root_object[NameObject("/PageLabels")] = DictionaryObject(
        {NameObject("/Nums"): nums}
    )
    labeled = BytesIO()
    writer.write(labeled)
    labels = ["i", "ii", "iii", "iv", "1", "2"]
    out.append(
        Sample(
            "pdf_page_labels",
            "pdf",
            labeled.getvalue(),
            {
                "text_contains": [f"PAGE-LABEL-{index + 1}" for index in range(6)],
                "min_pages": 6,
                "expect_tables": 0,
                # 锚点文本 → 期望 page_label（按文档 /PageLabels，不是页序）。
                "page_label_expected": {
                    f"PAGE-LABEL-{index + 1}": label
                    for index, label in enumerate(labels)
                },
            },
        )
    )
    return out


# --- DOCX --------------------------------------------------------------


def _docx_samples() -> list[Sample]:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    out: list[Sample] = []

    # 合并单元格：横向 gridSpan + 纵向 vMerge
    document = Document()
    document.add_paragraph(f"docx merged {SENTINEL}")
    table = document.add_table(rows=3, cols=3)
    table.cell(0, 0).text = "跨列头"
    table.cell(0, 0).merge(table.cell(0, 2))
    table.cell(1, 0).text = "纵向头"
    table.cell(1, 0).merge(table.cell(2, 0))
    table.cell(1, 1).text = "B1"
    table.cell(1, 2).text = "C1"
    table.cell(2, 1).text = "B2"
    table.cell(2, 2).text = "C2"
    buffer = _BytesSink()
    document.save(buffer)
    out.append(
        Sample(
            "docx_merged_table",
            "docx",
            buffer.getvalue(),
            {
                "text_contains": [f"docx merged {SENTINEL}", "跨列头", "纵向头", "B2"],
                "min_pages": 1,
                "expect_tables": 1,
                "table_contains": ["colspan", "rowspan", "跨列头"],
                "content_origin_expected": {"跨列头": "table"},
                "cjk_text": "跨列头纵向头B1C1",
                "table_structure": (
                    '<table><tr><td colspan="3">跨列头</td></tr>'
                    '<tr><td rowspan="2">纵向头</td><td>B1</td><td>C1</td></tr>'
                    "<tr><td>B2</td><td>C2</td></tr></table>"
                ),
            },
        )
    )

    # 嵌套表 + 超链接
    # 超链接直接写 OOXML：python-docx 1.2 的 `run.hyperlink` 赋值不再落盘，
    # 必须建 w:hyperlink + r:id 并登记外部关系，否则语料里根本没有链接。
    document = Document()
    document.add_paragraph(f"docx nested {SENTINEL}")
    outer = document.add_table(rows=1, cols=1)
    inner = outer.cell(0, 0).add_table(rows=1, cols=2)
    inner.cell(0, 0).text = "内层甲"
    inner.cell(0, 1).text = "内层乙"

    link_paragraph = document.add_paragraph("外链 ")
    run = link_paragraph.add_run("PUMICE-LINK")
    rel_id = document.part.relate_to(
        "https://example.invalid/pumice",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), rel_id)
    run._r.addnext(hyperlink)
    hyperlink.append(run._r)

    buffer = _BytesSink()
    document.save(buffer)
    out.append(
        Sample(
            "docx_nested_and_notes",
            "docx",
            buffer.getvalue(),
            {
                "text_contains": [f"docx nested {SENTINEL}", "内层甲", "内层乙", "PUMICE-LINK"],
                "min_pages": 1,
                "expect_tables": 1,
                # 嵌套表内容进外层单元格；超链接目标走 extra
                "table_contains": ["内层甲", "内层乙"],
                "extra_contains": ["https://example.invalid/pumice"],
            },
        )
    )
    return out


# --- PPTX --------------------------------------------------------------


def _pptx_samples() -> list[Sample]:
    from pptx import Presentation
    from pptx.util import Emu

    out: list[Sample] = []

    # group + 合并表 + 图表
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = f"pptx group {SENTINEL}"
    group = slide.shapes.add_group_shape()
    group.shapes.add_textbox(Emu(914400), Emu(914400), Emu(2000000), Emu(600000)).text_frame.text = (
        f"GROUP-TEXT-{SENTINEL}"
    )
    table_shape = slide.shapes.add_table(2, 2, Emu(914400), Emu(3000000), Emu(3000000), Emu(1000000))
    cell = table_shape.table.cell(0, 0)
    cell.text = "跨列"
    cell.merge(table_shape.table.cell(0, 1))
    table_shape.table.cell(1, 0).text = "行1甲"
    table_shape.table.cell(1, 1).text = "行1乙"
    buffer = _BytesSink()
    presentation.save(buffer)
    out.append(
        Sample(
            "pptx_group_and_table",
            "pptx",
            buffer.getvalue(),
            {
                "text_contains": [f"pptx group {SENTINEL}", f"GROUP-TEXT-{SENTINEL}", "跨列", "行1乙"],
                "min_pages": 1,
                "expect_tables": 1,
                "table_contains": ["colspan", "跨列"],
                "table_structure": (
                    '<table><tr><td colspan="2">跨列</td></tr>'
                    "<tr><td>行1甲</td><td>行1乙</td></tr></table>"
                ),
            },
        )
    )

    # notes + 隐藏页
    presentation = Presentation()
    visible = presentation.slides.add_slide(presentation.slide_layouts[5])
    visible.shapes.title.text = f"pptx notes {SENTINEL}"
    visible.notes_slide.notes_text_frame.text = f"SPEAKER-NOTE-{SENTINEL}"
    hidden = presentation.slides.add_slide(presentation.slide_layouts[5])
    hidden.shapes.title.text = f"pptx hidden {SENTINEL}"
    hidden._element.set("show", "0")
    buffer = _BytesSink()
    presentation.save(buffer)
    out.append(
        Sample(
            "pptx_notes_hidden",
            "pptx",
            buffer.getvalue(),
            {
                "text_contains": [
                    f"pptx notes {SENTINEL}",
                    f"SPEAKER-NOTE-{SENTINEL}",
                    f"pptx hidden {SENTINEL}",
                ],
                "min_pages": 2,
                "expect_tables": 0,
                # 隐藏页要显式标记，不能静默丢
                "warnings_contain": ["pptx_hidden_slide:1"],
                "extra_contains": ["hidden_slides"],
                # 演讲者备注必须是 notes，不能压成 body/footnote
                "content_origin_expected": {"SPEAKER-NOTE": "notes"},
                "heading_seq": [1, 1],
            },
        )
    )
    return out


# --- XLSX --------------------------------------------------------------


def _xlsx_samples() -> list[Sample]:
    from openpyxl import Workbook

    out: list[Sample] = []

    # 合并区
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "合并"
    sheet["A1"] = "跨列头"
    sheet.merge_cells("A1:C1")
    sheet["A2"] = "甲"
    sheet["B2"] = "乙"
    sheet["A3"] = 1
    buffer = _BytesSink()
    workbook.save(buffer)
    out.append(
        Sample(
            "xlsx_merged",
            "xlsx",
            buffer.getvalue(),
            {
                "text_contains": ["跨列头", "甲", "乙"],
                "min_pages": 1,
                "expect_tables": 1,
                "table_contains": ["colspan", "跨列头"],
                "table_structure": (
                    '<table><tr><td colspan="3">跨列头</td></tr>'
                    "<tr><td>甲</td><td>乙</td><td></td></tr>"
                    "<tr><td>1</td><td></td><td></td></tr></table>"
                ),
            },
        )
    )

    # 公式 + 隐藏 sheet + 超链接
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "可见"
    sheet["A1"] = "数量"
    sheet["A2"] = 3
    sheet["A3"] = 4
    sheet["B2"] = "=SUM(A2:A3)"
    sheet["C2"] = "链接"
    sheet["C2"].hyperlink = "https://example.invalid/pumice"
    hidden = workbook.create_sheet("隐藏")
    hidden["A1"] = f"hidden {SENTINEL}"
    hidden.sheet_state = "hidden"
    buffer = _BytesSink()
    workbook.save(buffer)
    out.append(
        Sample(
            "xlsx_formula_hidden",
            "xlsx",
            buffer.getvalue(),
            {
                "text_contains": ["数量", "链接"],
                "min_pages": 1,
                # 两个 sheet 各产一张表：可见表 + 隐藏表（隐藏页不静默丢）
                "expect_tables": 2,
                # 公式与隐藏标记走 extra（ADR-003 冻结字段面，不进内容块）
                "extra_contains": ["SUM(A2:A3)", "隐藏", "https://example.invalid/pumice"],
            },
        )
    )
    return out


# --- Markdown ------------------------------------------------------------


def _markdown_samples() -> list[Sample]:
    """Markdown 样本：检查结构保真（标题层级、列表、表格、代码块）。

    这是 `.md` 从纯文本管道拆出来后的守门样本——之前 `.md` 走 txt 管道，
    标题与表格全被压成散行，这套期望就是防它退回去的。
    """
    text = (
        f"# {SENTINEL} 标题\n"
        "\n"
        "正文段落，带 **粗体** 与 `行内代码`。\n"
        "\n"
        "## 二级标题\n"
        "\n"
        "- 列表项甲\n"
        "- 列表项乙\n"
        "\n"
        "1. 有序一\n"
        "2. 有序二\n"
        "\n"
        "```python\n"
        "print('bench')\n"
        "```\n"
        "\n"
        "| 列甲 | 列乙 |\n"
        "| --- | --- |\n"
        "| 值一 | 值二 |\n"
    )
    return [
        Sample(
            "markdown_structure",
            "markdown",
            text.encode("utf-8"),
            {
                "text_contains": [
                    f"{SENTINEL} 标题",
                    "正文段落",
                    "列表项甲",
                    "有序一",
                    "print('bench')",
                ],
                "min_pages": 1,
                "expect_tables": 1,
                "table_contains": ["列甲", "值二"],
                "table_structure": (
                    "<table><tr><th>列甲</th><th>列乙</th></tr>"
                    "<tr><td>值一</td><td>值二</td></tr></table>"
                ),
                # 标题层级序列与列表来源：压成纯文本时这两项会一起退化成 body
                "heading_seq": [1, 2],
                "content_origin_expected": {
                    "列表项甲": "list",
                    "有序一": "list",
                    "列甲": "table",
                },
                # 中文样本：CER 在纯 CJK 投影上算（metrics.cjk_only）
                "cjk_text": "标题正文段落带粗体与行内代码二级标题列表项甲列表项乙有序一有序二列甲列乙值一值二",
            },
        )
    ]


def build_soak_samples() -> list[Sample]:
    """长稳探测用的样本集。

    长稳要跑上万次迭代，样本必须小而快 —— 这里只用最轻的三种格式，
    覆盖纯文本、PDF 与 Office 三条解析路径。文档规模不影响泄漏行为：
    泄漏来自「每次解析的固定开销」（管道、临时文件、结果对象），与文档大小无关。
    """
    samples: list[Sample] = [
        Sample(name="soak_txt", format_id="txt", data=b"soak probe line\n" * 20),
    ]

    try:
        from reportlab.pdfgen import canvas

        sink = _BytesSink()
        pdf = canvas.Canvas(sink, pagesize=(595, 842))
        pdf.drawString(72, 760, "soak probe page")
        pdf.showPage()
        pdf.save()
        samples.append(Sample(name="soak_pdf", format_id="pdf", data=sink.getvalue()))
    except ImportError:
        pass

    try:
        from docx import Document

        doc = Document()
        doc.add_paragraph("soak probe paragraph")
        sink = _BytesSink()
        doc.save(sink)
        samples.append(Sample(name="soak_docx", format_id="docx", data=sink.getvalue()))
    except ImportError:
        pass

    return samples


class _BytesSink:
    """reportlab/openpyxl 只接受文件路径或 file-like，这里给一个内存文件。"""

    def __init__(self) -> None:
        self._buffer = BytesIO()

    def write(self, data: bytes) -> int:
        return self._buffer.write(data)

    def flush(self) -> None:
        self._buffer.flush()

    def tell(self) -> int:
        return self._buffer.tell()

    def getvalue(self) -> bytes:
        return self._buffer.getvalue()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._buffer, name)
