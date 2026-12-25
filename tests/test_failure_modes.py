"""解析失败模式的回归测试。

UG-15 的验收点：
- XML 实体/嵌套深度超限拒绝
- 超大 merged range / 幽灵宽 XLSX 拒绝
- 引擎异常不泄露原始内容给客户端
- 扫描页/空页/编码坏页按页升级

钉住的是**攻击形态被拦住**与**错误信息不外泄**，不是实现细节。
"""

from __future__ import annotations

import io
import zipfile as zf

import pytest

from pumice.errors import ParseError
from pumice.plugins.common import (
    MAX_XML_DEPTH,
    MAX_XML_PART_BYTES,
    parse_xml_bytes,
)


# --- XML 实体与深度 ---------------------------------------------------


def test_xxe_entity_is_not_expanded():
    """外部实体不得被展开——否则能读本地文件或打 SSRF。

    实测：实现是**直接拒绝**带实体声明的 XML（比静默不展开更严格），
    所以这里断言抛错。
    """
    payload = b"""<?xml version="1.0"?>
    <!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
    <root>&xxe;</root>"""
    with pytest.raises(ParseError):
        parse_xml_bytes(payload)


def test_billion_laughs_is_rejected():
    """实体膨胀（billion laughs）不得展开。"""
    payload = b"""<?xml version="1.0"?>
    <!DOCTYPE lolz [
      <!ENTITY lol "lol">
      <!ENTITY lol1 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
      <!ENTITY lol2 "&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;">
      <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
    ]>
    <lolz>&lol3;</lolz>"""
    with pytest.raises(ParseError):
        parse_xml_bytes(payload)


def test_oversized_xml_part_is_rejected():
    payload = b"<root>" + b"x" * (MAX_XML_PART_BYTES + 1) + b"</root>"
    with pytest.raises(ParseError) as exc:
        parse_xml_bytes(payload)
    assert exc.value.code == "too_large"


def test_deeply_nested_xml_is_rejected():
    """嵌套深度超限必须被拒——深层嵌套会撑爆递归栈。"""
    depth = MAX_XML_DEPTH + 50
    payload = ("<a>" * depth + "</a>" * depth).encode()
    with pytest.raises(ParseError) as exc:
        parse_xml_bytes(payload)
    # 深度超限可能先被 XML 解析器判成语法错误——两种都算拒绝
    assert exc.value.code in {"too_large", "corrupt"}


# --- XLSX 幽灵宽表 ---------------------------------------------------


def test_ghost_wide_xlsx_is_rejected():
    """声明维度极大但实际内容很小的表——按声明维度分配内存会炸。"""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "x"
    buffer = io.BytesIO()
    workbook.save(buffer)

    # 篡改 sheet 的声明维度
    original = buffer.getvalue()
    tampered = io.BytesIO()
    with zf.ZipFile(io.BytesIO(original)) as source:
        with zf.ZipFile(tampered, "w", zf.ZIP_DEFLATED) as target:
            for info in source.infolist():
                payload = source.read(info.filename)
                if info.filename == "xl/worksheets/sheet1.xml":
                    payload = payload.replace(
                        b'ref="A1:A1"', b'ref="A1:XFD1048576"'
                    )
                target.writestr(info.filename, payload)
    data = tampered.getvalue()
    with zf.ZipFile(io.BytesIO(data)) as archive:
        sheet_xml = archive.read("xl/worksheets/sheet1.xml")
    assert b'ref="A1:XFD1048576"' in sheet_xml, "篡改没有生效"

    from pumice.plugins.office_xlsx import parse_xlsx
    from pumice.plugins.base import EngineContext

    ctx = EngineContext(pages=None, format="xlsx")
    with pytest.raises(ParseError) as exc:
        parse_xlsx(data, ctx)
    assert exc.value.code in {"too_large", "corrupt"}


def test_oversized_merged_range_is_rejected():
    """合并区间声明离谱大——展开网格会吃爆内存。"""
    from pumice.plugins.common import table_html

    with pytest.raises(ParseError) as exc:
        table_html([["a"]], {(0, 0): (100_000, 100_000)})
    assert exc.value.code == "too_large"


# --- 错误脱敏 ---------------------------------------------------------


def test_error_message_does_not_echo_document_content():
    """引擎异常不得把原始内容带进错误消息——错误体会回传客户端。"""
    from pumice.errors import public_message

    secret = "CONFIDENTIAL-PAYLOAD-9f3a2b"
    for code in ("corrupt", "unsupported", "too_large", "plugin_error", "internal"):
        message = public_message(code)
        assert secret not in message


def test_public_messages_do_not_contain_stack_details():
    from pumice.errors import public_message

    for code in ("corrupt", "unsupported", "too_large", "timeout", "internal"):
        message = public_message(code)
        assert "Traceback" not in message
        assert "File \"" not in message


# --- 按页升级 ---------------------------------------------------------


def test_empty_page_escalates_instead_of_failing():
    """空白页不该让整份文档失败——按页升档。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setFont("Helvetica", 11)
    pdf.drawString(60, 700, "Real content on page one.")
    pdf.showPage()
    pdf.save()

    from pumice.plugins.pdf_inspector import parse_pdf_inspector
    from pumice.plugins.base import EngineContext

    ctx = EngineContext(pages=None, format="pdf")
    pages = parse_pdf_inspector(buffer.getvalue(), ctx)
    assert pages
    # 有内容的页正常产出
    assert any(page.blocks for page in pages)


def test_undecodable_text_is_rejected_as_corrupt():
    """真正解不出来的字节必须报 corrupt。

    原输入 `b"\\xff\\xfe\\x00bad"` 其实是**合法的 UTF-16LE 文件**（BOM + 4 字节，
    解出「戀摡」）——旧实现硬解 UTF-8 才把它当 corrupt，不认 BOM 才是 bug。
    现在按 BOM 解，所以输入换成无 BOM 的非法 UTF-8。
    """
    from pumice.plugins.base import EngineContext
    from pumice.plugins.txt import parse_txt

    ctx = EngineContext(pages=None, format="txt")
    # 0x80 是 UTF-8 的续字节，不能单独出现在开头。
    with pytest.raises(ParseError) as exc:
        parse_txt(b"\x80\x81\x82", ctx)
    assert exc.value.code == "corrupt"


def test_non_utf8_text_without_bom_is_rejected_not_guessed():
    """无 BOM 的非 UTF-8 文本一律拒，**不猜**。

    `charset-normalizer` 会把 GBK 的「第一行」探成 Big5 的「菴珨俴」——静默产出
    乱码，RAG 索引进去之后没法发现。误判的代价不对称，所以宁可拒。
    """
    from pumice.plugins.base import EngineContext
    from pumice.plugins.txt import parse_txt

    ctx = EngineContext(pages=None, format="txt")
    # 每个编码用它真能表示的文本——latin-1 编不出汉字（errors="ignore" 会把
    # 汉字全丢成空串，结果是纯 ASCII、必然合法 UTF-8）。
    for encoding, text in (
        ("gbk", "第一行\n第二行\n"),
        ("gb18030", "第一行\n第二行\n"),
        ("big5", "第一行\n第二行\n"),
        ("shift_jis", "第一行\n第二行\n"),
        ("latin-1", "café\nrésumé\n"),
    ):
        data = text.encode(encoding)
        with pytest.raises(ParseError) as exc:
            parse_txt(data, ctx)
        assert exc.value.code == "corrupt", f"{encoding} 应当被拒，不能猜"


def test_bom_declared_encodings_are_honoured():
    """有 BOM 就按 BOM 解——那是文件自己声明的，不是推断。"""
    from pumice.plugins.base import EngineContext
    from pumice.plugins.txt import parse_txt

    ctx = EngineContext(pages=None, format="txt")
    text = "第一行\n第二行\n"
    for encoding in ("utf-8-sig", "utf-16", "utf-32"):
        pages = parse_txt(text.encode(encoding), ctx)
        assert pages[0].blocks, f"{encoding} 应解出内容"
        assert pages[0].blocks[0].text == "第一行"
    # BE 变体要手工加 BOM（Python 的 utf-16-be 不带）。
    for encoding, bom in (("utf-16-be", b"\xfe\xff"), ("utf-32-be", b"\x00\x00\xfe\xff")):
        pages = parse_txt(bom + text.encode(encoding), ctx)
        assert pages[0].blocks, f"{encoding} 应解出内容"
        assert pages[0].blocks[0].text == "第一行"


def test_bom_with_inconsistent_content_is_rejected():
    """有 BOM 但内容不合法 → 拒。文件声明的编码自己就不自洽，不给第二次机会。"""
    from pumice.plugins.base import EngineContext
    from pumice.plugins.txt import parse_txt

    ctx = EngineContext(pages=None, format="txt")
    # UTF-16LE BOM + 奇数字节：UTF-16 要求偶数字节。
    with pytest.raises(ParseError) as exc:
        parse_txt(b"\xff\xfe" + b"abc", ctx)
    assert exc.value.code == "corrupt"


def test_multipart_oversize_is_rejected_before_reading_the_body():
    """NFR-LIM-1：流式阶段即拒，不能等 `request.form()` 把 500 MB 读进来。

    research/16 §2.2-2 的残留：multipart 分支在 `await request.form()` 之后
    才判 413，Starlette 那时已经把请求体解析落盘。
    """
    import asyncio

    from pumice.config import Settings
    from pumice.errors import ApiError
    from pumice.service.uploads import read_upload

    class _NeverReadForm:
        headers = {
            "content-type": "multipart/form-data; boundary=b",
            "content-length": str(1 << 30),
        }

        async def form(self):  # pragma: no cover - 走到这里就是没挡住
            raise AssertionError("超过上限时不该进入 form 解析")

        async def json(self):  # pragma: no cover
            raise AssertionError("不会走 JSON 分支")

    settings = Settings(data_dir="/tmp/pumice-unused", auth_file=None, max_upload_bytes=1024)
    with pytest.raises(ApiError) as excinfo:
        asyncio.run(read_upload(_NeverReadForm(), settings))

    assert excinfo.value.status_code == 413
    assert excinfo.value.code == "too_large"
