"""容器内四种主格式的真实解析验证。

比 smoke.py 更进一步：它只验 txt，这里验 PDF/DOCX/XLSX/PPTX 在**镜像里**
真能解析出内容（引擎的原生扩展、字体、编码都在镜像内）。

**样本不依赖 dev 依赖**：reportlab 是开发期依赖，交付镜像里没有——PDF 样本
手写最小 PDF 文件，其余三种用运行时依赖里的库生成。

用法：python image_parse_check.py
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
from pathlib import Path


def _pdf() -> bytes:
    """手写一个最小 PDF。不依赖任何第三方库——镜像里没有 reportlab。"""
    # 用一个 Type1 标准字体，跨平台可解析。
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        None,  # 内容流，稍后填
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    text = b"BT /F1 14 Tf 70 720 Td (IMAGE-CHECK-PDF) Tj ET"
    stream = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text)
    objects[3] = stream

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + body + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref_at,
    )
    return bytes(out)


def _docx() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("IMAGE-CHECK-DOCX", level=1)
    document.add_paragraph("Body line proving the DOCX engine works in image.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "IMAGE-CHECK-XLSX"
    sheet["A2"] = "row two"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pptx() -> bytes:
    from pptx import Presentation

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "IMAGE-CHECK-PPTX"
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


CASES = (
    ("pdf", "pdf", _pdf, "IMAGE-CHECK-PDF"),
    ("docx", "docx", _docx, "IMAGE-CHECK-DOCX"),
    ("xlsx", "xlsx", _xlsx, "IMAGE-CHECK-XLSX"),
    ("pptx", "pptx", _pptx, "IMAGE-CHECK-PPTX"),
)


def main() -> int:
    from pumice.kernel.runner import Kernel

    failures = 0
    with tempfile.TemporaryDirectory(prefix="pumice-image-check-") as tmp:
        for format_id, suffix, builder, sentinel in CASES:
            path = Path(tmp) / f"sample.{suffix}"
            path.write_bytes(builder())
            try:
                result, _events = Kernel().parse(format_id, "", path)
            except Exception as exc:  # noqa: BLE001 - 冒烟脚本要报全部失败
                print(json.dumps({"format": format_id, "ok": False, "error": str(exc)[:200]}))
                failures += 1
                continue
            # XLSX 的产出是表格（TableBlock），不是段落——两处都要查。
            text = " ".join(
                getattr(block, "text", "") or getattr(block, "html", "")
                for block in result.content
                if getattr(block, "type", "") in ("text", "table")
            )
            ok = sentinel in text
            print(
                json.dumps(
                    {
                        "format": format_id,
                        "ok": ok,
                        "blocks": len(result.content),
                        "engine": result.extra.get("engine__primary", ""),
                        "hasSentinel": ok,
                    }
                )
            )
            if not ok:
                failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
