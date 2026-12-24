"""PDF 图片块、权限加密放行、DOCX 截断上报的回归。

三件都是 research/16 §3.1 记的 C 类缺口：
- PDF 一直不产 `ImageBlock`（图表/插图整块丢失）；
- 仅权限加密（空密码可开）的 PDF 被一律 422 拒收（file-parser-api 已放行）；
- `docx_block_limit` 只写 warnings、不写 `truncate_reasons`，`Diagnostics.truncated` 恒 False。
"""

from __future__ import annotations

import io

import pytest

from pumice.errors import ParseError
from pumice.plugins.registry import load_modules
from pumice.router import route


@pytest.fixture(autouse=True)
def _loaded():
    load_modules()


def _pdf_with_image() -> bytes:
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    image = Image.new("RGB", (60, 40), (200, 20, 20))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    buffer.seek(0)
    sink = io.BytesIO()
    pdf = canvas.Canvas(sink, pagesize=(612, 792))
    pdf.setFont("Helvetica", 12)
    pdf.drawString(72, 700, "hello world")
    pdf.drawImage(ImageReader(buffer), 100, 500, 120, 90)
    pdf.showPage()
    pdf.save()
    return sink.getvalue()


def _encrypted(data: bytes, *, user_password: str) -> bytes:
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    writer.encrypt(user_password=user_password, owner_password="owner", permissions_flag=0)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_pdf_produces_image_block_with_bbox():
    pytest.importorskip("pdf_inspector")
    outcome = route(_pdf_with_image(), "pdf")
    images = [block for block in outcome.result.content if block.type == "image"]
    assert images, "PDF 里的嵌入图应产出 ImageBlock"
    block = images[0]
    assert block.image_id and block.image_id.startswith("sha256:")
    assert block.bbox is not None
    # 图在页面中部偏右（100..220pt / 612pt 宽）——bbox 应落在同一量级
    assert 0.1 < block.bbox.x0 < 0.25
    assert 0.3 < block.bbox.x1 < 0.45
    assert 0.25 < block.bbox.y0 < 0.45
    assert 0.3 < block.bbox.y1 < 0.5


def test_pdf_image_block_carries_no_local_path():
    """NFR-SEC-8：image_id 只暴露哈希，不能出现本地路径。"""
    pytest.importorskip("pdf_inspector")
    outcome = route(_pdf_with_image(), "pdf")
    blob = outcome.result.model_dump_json()
    assert "/tmp" not in blob
    assert "file://" not in blob


def test_permission_encrypted_pdf_is_parsed():
    """仅权限加密（空密码可开）放行，结果是原文内容。"""
    pytest.importorskip("pdf_inspector")
    encrypted = _encrypted(_pdf_with_image(), user_password="")
    outcome = route(encrypted, "pdf")
    text = "\n".join(
        block.text for block in outcome.result.content if block.type == "text"
    )
    assert "hello world" in text
    assert outcome.result.extra["engine__pdf_inspector"]["permission_encrypted"] is True


def test_password_protected_pdf_is_still_rejected():
    """需要打开口令的 PDF 照旧拒收，错误码稳定为 encrypted。"""
    pytest.importorskip("pdf_inspector")
    with pytest.raises(ParseError) as excinfo:
        route(_encrypted(_pdf_with_image(), user_password="open-sesame"), "pdf")
    assert excinfo.value.code == "encrypted"


def test_docx_block_limit_is_reported_as_truncated(monkeypatch):
    """`docx_block_limit` 必须进 truncate_reasons，不能只留在 warnings 里。"""
    from pumice.plugins import office_docx

    docx = pytest.importorskip("docx")
    document = docx.Document()
    for index in range(6):
        document.add_paragraph(f"段落 {index}")
    buffer = io.BytesIO()
    document.save(buffer)

    monkeypatch.setattr(office_docx, "_MAX_BLOCKS", 2)
    outcome = route(buffer.getvalue(), "docx")
    diagnostics = outcome.result.diagnostics
    assert "docx_block_limit" in diagnostics.warnings
    assert diagnostics.truncated is True
    assert "docx_block_limit" in diagnostics.truncate_reasons
