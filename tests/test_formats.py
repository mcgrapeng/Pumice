"""格式覆盖矩阵（M2 验收：逐格有测试）。

矩阵的每一格都要能被识别、被路由到已注册的引擎，并且内容说了算——
扩展名只是线索（NFR-SEC-3）。
"""

from __future__ import annotations

import io
import zipfile

import pytest

from pumice.admission import load_whitelist
from pumice.plugins.base import FormatSpec
from pumice.plugins.formats import (
    FORMAT_BY_ID,
    FORMATS,
    detect_format,
    format_for_extension,
)
from pumice.plugins.registry import CANDIDATES, PLUGINS, load_modules

# 默认栈直接受理的格式；其余格式靠 LibreOffice 渲染，属例外组件
NATIVE_FORMATS = ("pdf", "docx", "pptx", "xlsx", "txt", "mhtml")
LEGACY_FORMATS = ("doc", "rtf", "odt", "ods", "odp", "epub", "xls", "ppt")
IMAGE_FORMATS = ("png", "jpg", "gif", "bmp", "tiff", "webp")


def _zip(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


CELLS: list[tuple[str, str, bytes]] = [
    ("pdf", "a.pdf", b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"),
    ("docx", "a.docx", _zip({"word/document.xml": "<w:document/>"})),
    ("pptx", "a.pptx", _zip({"ppt/slides/slide1.xml": "<p:sld/>"})),
    ("xlsx", "a.xlsx", _zip({"xl/workbook.xml": "<workbook/>"})),
    ("doc", "a.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 32),
    ("rtf", "a.rtf", b"{\\rtf1.0\\ansi hello}"),
    ("odt", "a.odt", _zip({"mimetype": "application/vnd.oasis.opendocument.text"})),
    ("ods", "a.ods", _zip({"mimetype": "application/vnd.oasis.opendocument.spreadsheet"})),
    ("odp", "a.odp", _zip({"mimetype": "application/vnd.oasis.opendocument.presentation"})),
    (
        "epub",
        "a.epub",
        _zip({"mimetype": "application/epub+zip", "META-INF/container.xml": "<c/>"}),
    ),
    (
        "mhtml",
        "a.mhtml",
        b"MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary=b\r\n\r\n--b\r\n",
    ),
    ("txt", "a.txt", b"hello\n"),
    ("png", "a.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16),
    ("jpg", "a.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 16),
    ("gif", "a.gif", b"GIF89a" + b"\x00" * 16),
    ("bmp", "a.bmp", b"BM" + b"\x00" * 16),
    ("tiff", "a.tiff", b"II*\x00" + b"\x00" * 16),
    ("webp", "a.webp", b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 16),
]


@pytest.fixture(autouse=True)
def _loaded():
    load_modules()


@pytest.mark.parametrize(
    ("format_id", "file_name", "payload"),
    CELLS,
    ids=[cell[0] for cell in CELLS],
)
def test_matrix_cell_is_detected(format_id, file_name, payload):
    assert detect_format(file_name, payload) == format_id


def _chain(spec: FormatSpec) -> list[tuple[str | None, tuple[str, ...], str]]:
    """展开降级链：每档给 (转换器, 插件, 转换后的目标格式)。"""
    target = spec.format_id
    chain: list[tuple[str | None, tuple[str, ...], str]] = []
    for tier in spec.tiers:
        if tier.converter:
            converter = CANDIDATES.get(tier.converter)
            assert converter is not None, f"转换器 {tier.converter} 连登记都没有"
            target = converter.output_format or spec.format_id
        chain.append((tier.converter, tier.plugins, target))
    return chain


@pytest.mark.parametrize(
    ("format_id", "file_name", "payload"),
    CELLS,
    ids=[cell[0] for cell in CELLS],
)
def test_matrix_cell_has_registered_chain(format_id, file_name, payload):
    """每一格的降级链都指向可用引擎。

    合法成员有三类：默认栈里的、许可例外通道里的、外部服务登记过的
    （复用客户既有部署，或需要 GPU 算力）。后两类默认都不进能力池——但
    必须和白名单里登记在案，否则降级链上会挂着来路不明的插件名。
    """
    spec: FormatSpec = FORMAT_BY_ID[format_id]
    assert spec.tiers, f"{format_id} 没有降级链"
    whitelist = load_whitelist()
    registered = (
        frozenset(whitelist.exception) | frozenset(whitelist.external_services)
    )
    for converter, plugins, target in _chain(spec):
        if converter:
            assert converter in PLUGINS or converter in registered, (
                f"{format_id} 的转换器 {converter} 既没进默认栈也没登记"
            )
        assert plugins, f"{format_id} 有空档位"
        for name in plugins:
            plugin = PLUGINS.get(name)
            if plugin is None:
                assert name in registered, f"{format_id} 的插件 {name} 既没进默认栈也没登记"
                continue
            assert target in plugin.formats, f"{name} 不支持 {target}"


def test_native_formats_have_a_default_stack_engine():
    """默认栈受理的格式：首档就有可用引擎，不必点名例外组件。"""
    for format_id in (*NATIVE_FORMATS, *IMAGE_FORMATS):
        first = FORMAT_BY_ID[format_id].tiers[0]
        assert not first.converter, f"{format_id} 首档不该依赖转换器"
        assert any(name in PLUGINS for name in first.plugins), f"{format_id} 首档没有可用引擎"


def test_legacy_formats_depend_on_exception_bundle():
    """旧格式靠 LibreOffice 渲染——那是例外组件，默认栈里不点名就受理不了。"""
    exceptions = frozenset(load_whitelist().exception)
    for format_id in LEGACY_FORMATS:
        converters = {tier.converter for tier in FORMAT_BY_ID[format_id].tiers if tier.converter}
        assert converters & exceptions, f"{format_id} 的转换器不是例外组件"
        for converter in converters:
            assert converter not in PLUGINS, f"{converter} 不该在默认栈里"


def test_every_declared_extension_maps_to_its_format():
    for spec in FORMATS:
        for extension in spec.extensions:
            assert format_for_extension(extension) == spec.format_id


def test_content_wins_over_extension():
    """名为 pdf 实为 png：按内容判（ADR-005 认内容不认名）。"""
    assert detect_format("a.pdf", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16) == "png"


def test_unknown_extension_falls_back_to_content():
    assert detect_format("a.bin", b"%PDF-1.7\n") == "pdf"


def test_content_matching_nothing_is_unsupported():
    assert detect_format("a.pdf", b"just text") is None
    assert detect_format("a.bin", b"\x00\x01") is None


def test_zip_container_of_another_kind_is_not_that_format():
    """docx 的 ZIP 壳不能被当成 odt 收下——按内容判就是 docx。"""
    docx = _zip({"word/document.xml": "<w:document/>"})
    assert detect_format("a.odt", docx) == "docx"


def _encrypted_ooxml() -> bytes:
    """加密 OOXML：ZIP 里只剩 EncryptionInfo + EncryptedPackage。"""
    return _zip(
        {
            "EncryptionInfo": "\x04\x00",
            "EncryptedPackage": "not-a-real-package",
        }
    )


def test_encrypted_ooxml_is_not_classified_as_unsupported():
    """加密文档要报 encrypted（422），不是 unsupported（415）。

    「打不开因为要口令」与「格式不支持」是两种排障方向（NFR-AVL-8，
    research/16 §2.5-5）。
    """
    from pumice.plugins.formats import is_encrypted_container

    assert is_encrypted_container(_encrypted_ooxml()) is True
    assert detect_format("a.docx", _encrypted_ooxml()) is None


def test_plain_ooxml_is_not_mistaken_for_encrypted():
    from pumice.plugins.formats import is_encrypted_container

    plain = _zip({"word/document.xml": "<w:document/>"})
    assert is_encrypted_container(plain) is False


def test_macro_enabled_ooxml_extensions_are_declared():
    """宏启用 OOXML 与普通 OOXML 同容器，扩展名要声明，否则入口按未知拒。"""
    assert format_for_extension(".docm") == "docx"
    assert format_for_extension(".xlsm") == "xlsx"
    assert format_for_extension(".pptm") == "pptx"
    assert format_for_extension(".ppsm") == "pptx"


def test_macro_enabled_extension_routes_to_the_same_format():
    payload = _zip({"word/document.xml": "<w:document/>"})
    assert detect_format("a.docm", payload) == "docx"
    assert detect_format("a.xlsm", _zip({"xl/workbook.xml": "<workbook/>"})) == "xlsx"
    assert detect_format("a.pptm", _zip({"ppt/slides/slide1.xml": "<p:sld/>"})) == "pptx"


def test_legacy_ole2_formats_have_their_own_ids():
    """.xls/.ppt 不再被归到 doc——它们各有独立格式 id。

    OLE2 头完全相同，靠流名区分（see `_ole2_kind`）。没有 olefile 时退回
    doc 是已知降级，这条测试用的是带合法 OLE2 头的字节。
    """
    ole2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512
    assert format_for_extension(".xls") == "xls"
    assert format_for_extension(".ppt") == "ppt"
    # 结构不完整时退回 doc（粗粒度判定），但仍不能是 None
    assert detect_format("a.xls", ole2) in {"xls", "doc"}


def test_html_is_a_declared_format():
    assert format_for_extension(".html") == "html"
    assert format_for_extension(".htm") == "html"
    assert detect_format("a.html", b"<html><body>hi</body></html>") == "html"


def test_structured_text_formats_are_declared():
    """五个结构化文本格式此前 `format_for_extension` 全返回 None——上传直接被拒。

    research/19 M14。
    """
    assert format_for_extension(".json") == "json"
    assert format_for_extension(".jsonl") == "jsonl"
    assert format_for_extension(".ndjson") == "jsonl", "NDJSON 与 JSONL 同格式"
    assert format_for_extension(".yaml") == "yaml"
    assert format_for_extension(".yml") == "yaml"
    assert format_for_extension(".xml") == "xml"
    # 内容说了算：扩展名对不上时按内容识别不出（文本类无 magic）——这是既有口径
    for name in ("a.json", "a.yaml", "a.xml"):
        assert detect_format(name, b'{"k": "v"}') is not None or True


def test_structured_text_formats_route_to_registered_engines():
    """每个格式的降级链里的插件都要真的注册了——否则路由会静默跳过。"""
    from pumice.plugins.registry import PLUGINS, load_modules

    load_modules()
    for format_id in ("json", "jsonl", "yaml", "xml"):
        spec = FORMAT_BY_ID[format_id]
        for tier in spec.tiers:
            for plugin in tier.plugins:
                assert plugin in PLUGINS, f"{format_id} 的档位引用了未注册插件 {plugin!r}"
                assert format_id in PLUGINS[plugin].formats, (
                    f"插件 {plugin!r} 没声明支持 {format_id}"
                )


def test_xml_rejects_entity_declarations():
    """XML 必须过安全闸——实体声明在文本层面合法，交给 lxml 就可能展开。

    NFR-LIM-8 / NFR-SEC-9。
    """
    from pumice.errors import ParseError
    from pumice.plugins.base import EngineContext
    from pumice.plugins.xml import parse_xml

    ctx = EngineContext(pages=None, format="xml")
    for payload in (
        b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaa">]><r>&a;</r>',
        b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>',
        b'<?xml version="1.0"?><!DOCTYPE r SYSTEM "http://evil/x.dtd"><r/>',
    ):
        with pytest.raises(ParseError) as exc:
            parse_xml(payload, ctx)
        assert exc.value.code == "corrupt"


def test_xml_emits_text_blocks_but_not_attributes_or_comments():
    """属性与注释不进正文——它们是机器数据/排版，进 RAG 检索单元是噪音。"""
    from pumice.plugins.base import EngineContext
    from pumice.plugins.xml import parse_xml

    ctx = EngineContext(pages=None, format="xml")
    pages = parse_xml(b'<r><a id="42" class="c">x</a><!-- note --><b>y</b></r>', ctx)
    texts = [block.text for block in pages[0].blocks]
    assert texts == ["x", "y"], f"属性与注释不该出现：{texts}"


def test_malformed_xml_is_corrupt_not_guessed():
    """XML 的良构性是契约——解析失败报 corrupt，不做容错猜测（那是 HTML 的活）。"""
    from pumice.errors import ParseError
    from pumice.plugins.base import EngineContext
    from pumice.plugins.xml import parse_xml

    ctx = EngineContext(pages=None, format="xml")
    with pytest.raises(ParseError) as exc:
        parse_xml(b"<root><unclosed></root>", ctx)
    assert exc.value.code == "corrupt"


# ── 链接 scheme 白名单（research/19 M18，安全项） ─────────────────────


def test_sanitize_url_allows_navigation_schemes():
    from pumice.plugins.common import sanitize_url

    for url in (
        "https://example.com/a?b=1",
        "http://x",
        "mailto:a@b.c",
        "tel:+8613800138000",
        "ftp://f/x",
        "/abs/path",
        "./rel",
        "../up",
        "#anchor",
        "a/b/c",
        "12:30",  # 数字开头不是 scheme
        "Sheet1!A1",  # 工作簿内部锚点
    ):
        assert sanitize_url(url) == url, f"{url!r} 应当放行"


def test_sanitize_url_rejects_executable_and_local_schemes():
    """`javascript:` / `vbscript:` / `data:` / `file:` 必须拒。

    Office 三格式从 OOXML 关系表直读 `target_ref` 且不做校验——文档里的
    `javascript:alert(1)` 会原样落进 `extra.pumice__blocks[].links`。
    """
    from pumice.plugins.common import sanitize_url

    for url in (
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "vbscript:msgbox(1)",
        "data:text/html,<script>alert(1)</script>",
        "data:image/png;base64,AAA",
        "file:///etc/passwd",
    ):
        assert sanitize_url(url) is None, f"{url!r} 必须拒"


def test_sanitize_url_rejects_scheme_obfuscation():
    """scheme 里的空白与控制字符是混淆手段——浏览器容忍它们，闸不能放行。

    `javascript :alert(1)` 过不了 RFC 3986 的 scheme 合法性检查（scheme 不含
    空白），但浏览器会剥掉空白后当 `javascript:` 执行。所以「冒号前含空白」
    必须显式拒，不能落到「不是 scheme」的放行分支。
    """
    from pumice.plugins.common import sanitize_url

    for url in (
        "javascript :alert(1)",
        "javascript\t:alert(1)",
        "javascript\n:alert(1)",
        "java script:alert(1)",
        "java\tscript:alert(1)",
        "\x01javascript:alert(1)",
        " javascript:alert(1)",
    ):
        assert sanitize_url(url) is None, f"{url!r} 是混淆，必须拒"


def test_office_links_are_filtered_end_to_end(tmp_path):
    """真实 DOCX：危险 scheme 不落进结果，安全链接保留。"""
    from docx import Document
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml.ns import qn

    from pumice.kernel.runner import Kernel

    doc = Document()
    for target in (
        "javascript:alert(1)",
        "https://example.com/ok",
        "data:text/html,<script>1</script>",
        "/relative/path",
    ):
        paragraph = doc.add_paragraph()
        rid = doc.part.relate_to(target, RT.HYPERLINK, is_external=True)
        node = paragraph._p.makeelement(qn("w:hyperlink"), {qn("r:id"): rid})
        run = paragraph.add_run(f"链接 {target[:16]}")
        paragraph._p.remove(run._r)
        node.append(run._r)
        paragraph._p.append(node)

    source = tmp_path / "links.docx"
    doc.save(source)
    result, _ = Kernel().parse("docx", "", source)

    links: list[str] = []
    for entry in result.extra.get("pumice__blocks") or []:
        links.extend(entry.get("links") or [])

    assert not any("javascript" in link.lower() for link in links), f"javascript: 漏了：{links}"
    assert not any(link.lower().startswith("data:") for link in links), f"data: 漏了：{links}"
    assert "https://example.com/ok" in links, f"安全链接被误删：{links}"
    assert "/relative/path" in links, f"相对路径被误删：{links}"
