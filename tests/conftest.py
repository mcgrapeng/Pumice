"""测试夹具。"""

from __future__ import annotations

import os
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from pumice.auth import Authenticator, TenantQuota
from pumice.config import Settings
from pumice.service.app import create_app


@pytest.fixture(scope="session")
def real_documents(tmp_path_factory) -> dict[str, tuple[str, bytes]]:
    """真实可解析的文档，按格式给出 (文件名, 字节)。

    矩阵只验识别与路由不够——假字节能过检测，过不了引擎。夹具用真实库写出来，
    让每一格都真的解析一遍。
    """
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation
    from reportlab.pdfgen import canvas

    root = tmp_path_factory.mktemp("real-docs")

    docx = Document()
    docx.add_paragraph("Pumice 真实解析 第一段")
    docx.add_paragraph("second paragraph")
    table = docx.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "表头A"
    table.cell(0, 1).text = "表头B"
    table.cell(1, 0).text = "值1"
    table.cell(1, 1).text = "值2"
    docx.save(root / "a.docx")

    pptx = Presentation()
    slide = pptx.slides.add_slide(pptx.slide_layouts[1])
    title = slide.shapes.title
    assert title is not None
    title.text = "幻灯片标题"
    body = slide.placeholders[1]
    assert body.has_text_frame
    body.text_frame.text = "正文内容"  # type: ignore[union-attr]
    pptx.save(root / "a.pptx")

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet["A1"] = "姓名"
    sheet["B1"] = "分数"
    sheet["A2"] = "张三"
    sheet["B2"] = 95
    workbook.save(root / "a.xlsx")

    pdf = canvas.Canvas(str(root / "a.pdf"))
    pdf.setFont("Helvetica", 12)
    pdf.drawString(72, 720, "page one text")
    pdf.showPage()
    pdf.drawString(72, 720, "page two text")
    pdf.showPage()
    pdf.save()

    return {
        fmt: (f"a.{fmt}", (root / f"a.{fmt}").read_bytes())
        for fmt in ("pdf", "docx", "pptx", "xlsx")
    }


@pytest.fixture(scope="session")
def split_table_pdf(tmp_path_factory) -> tuple[str, bytes]:
    """一张被页边界切成两块的表：行号跨页连续，页边界处不重复表头（NFR-OBS-9）。"""
    from reportlab.pdfgen import canvas

    path = tmp_path_factory.mktemp("split-table") / "split-table.pdf"
    pdf = canvas.Canvas(str(path))
    y = 750
    for row in range(1, 71):
        pdf.setFont("Helvetica", 10)
        pdf.drawString(72, y, f"{row:03d} 单元格内容 {row}")
        y -= 14
        if y < 60:
            pdf.showPage()
            y = 750
    pdf.save()
    return "split-table.pdf", path.read_bytes()


@pytest.fixture
def plugin_module(tmp_path, monkeypatch):
    """写一个临时插件模块，并让内核子进程也能 import 到它。"""

    def _make(name: str, source: str) -> str:
        (tmp_path / f"{name}.py").write_text(source, encoding="utf-8")
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv(
            "PYTHONPATH",
            os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")]),
        )
        monkeypatch.setenv("PUMICE_PLUGIN_MODULES", name)
        return name

    return _make


@pytest.fixture
def auth() -> Authenticator:
    """两个租户：tenant-a 配额宽松，tenant-b 配额为 0（用来触发配额 429）。"""
    return Authenticator(
        api_keys={"key-a": ("tenant-a", "a"), "key-b": ("tenant-b", "b")},
        quotas={
            "tenant-a": TenantQuota(max_concurrent_tasks=4, max_queued_tasks=100),
            "tenant-b": TenantQuota(max_concurrent_tasks=0, max_queued_tasks=0),
        },
    )


@pytest.fixture
def client_factory(tmp_path, auth):
    """按需构造接入层实例，数据目录隔离在 tmp_path 下。"""

    @contextmanager
    def _make(**overrides):
        settings = Settings(data_dir=tmp_path / "data", **overrides)
        with TestClient(create_app(settings, auth)) as instance:
            yield instance

    return _make


@pytest.fixture
def client(client_factory):
    with client_factory() as instance:
        yield instance
