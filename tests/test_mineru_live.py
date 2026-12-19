"""MinerU 真机联调（默认跳过）。

打客户环境里真实运行的 MinerU 服务，验证协议契约没漂。

跑法：

    PUMICE_MINERU_URL=http://<host>:8015/file_parse \
        python3 -m pytest tests/test_mineru_live.py -q

没有设 `PUMICE_MINERU_URL` 就跳过——测试不能依赖客户环境的实例。
"""

from __future__ import annotations

import io

import pytest

from pumice.external_service import ENV_MINERU_URL
from pumice.plugins.base import EngineContext

pytestmark = pytest.mark.skipif(
    not __import__("os").environ.get(ENV_MINERU_URL, "").strip(),
    reason=f"未设置 {ENV_MINERU_URL}，跳过真机联调",
)


def _two_page_pdf() -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    doc = canvas.Canvas(buffer, pagesize=A4)
    doc.drawString(100, 750, "MinerU live test page one")
    doc.showPage()
    doc.drawString(100, 750, "MinerU live test page two")
    doc.showPage()
    doc.save()
    return buffer.getvalue()


def test_live_mineru_extracts_text_per_page():
    from pumice.plugins.mineru import parse_mineru_pdf

    results = parse_mineru_pdf(
        _two_page_pdf(), EngineContext(format="pdf", options={}, pages=None)
    )
    assert len(results) == 2
    texts = [
        block.text
        for r in results
        for block in r.blocks
        if getattr(block, "type", "") == "text"
    ]
    assert any("page one" in text for text in texts)
    assert any("page two" in text for text in texts)


def test_live_mineru_respects_page_span():
    """只请求部分页时，不该把别的页带回来。"""
    from pumice.plugins.mineru import parse_mineru_pdf

    results = parse_mineru_pdf(
        _two_page_pdf(), EngineContext(format="pdf", options={}, pages=(0,))
    )
    assert len(results) == 1
    assert results[0].page_number == 0
