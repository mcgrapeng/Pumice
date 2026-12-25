"""格式覆盖矩阵（M2 验收：逐格有测试）。

矩阵的每一格都要能被识别、被路由到已注册的引擎，并且内容说了算——
扩展名只是线索（NFR-SEC-3）。
"""

from __future__ import annotations

import io
import zipfile

import pytest
from pypdf.generic import NameObject, NumberObject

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
    # 内容说了算：扩展名与内容一致时按扩展名受理（文本类无 magic，扩展名是唯一线索）
    assert detect_format("a.json", b'{"k": "v"}') == "json"
    assert detect_format("a.jsonl", b'{"k": "v"}\n') == "jsonl"
    assert detect_format("a.ndjson", b"{}\n") == "jsonl"
    assert detect_format("a.yaml", b"k: v\n") == "yaml"
    assert detect_format("a.xml", b"<a/>") == "xml"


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


# ── M15：CSV 产出 TableBlock ─────────────────────────────────────────


def test_csv_is_its_own_format_not_txt():
    """`.csv` 此前归在 `txt` 里走 plain-text，按行切块——行列结构全丢。"""
    assert format_for_extension(".csv") == "csv"
    assert format_for_extension(".txt") == "txt"
    spec = FORMAT_BY_ID["csv"]
    assert spec.tiers[0].plugins[0] == "csv"


def test_csv_produces_a_table_block():
    from pumice.plugins.base import EngineContext
    from pumice.plugins.csv import parse_csv

    ctx = EngineContext(pages=None, format="csv")
    pages = parse_csv(b"name,age\nalice,30\nbob,25\n", ctx)
    assert len(pages[0].blocks) == 1
    block = pages[0].blocks[0]
    assert block.type == "table", "CSV 必须产出 TableBlock，不是 TextBlock"
    assert "<td>name</td>" in block.html
    assert "<td>alice</td>" in block.html
    assert pages[0].extra["pumice__csv__rows"] == 3


def test_csv_handles_quoted_commas_and_newlines():
    """引号内的逗号与换行是一个单元格——`csv` 模块自己处理。"""
    from pumice.plugins.base import EngineContext
    from pumice.plugins.csv import parse_csv

    ctx = EngineContext(pages=None, format="csv")
    pages = parse_csv(b'a,b\n"x,y",2\n"line1\nline2",3\n', ctx)
    html = pages[0].blocks[0].html
    assert "x,y" in html
    assert "line1\nline2" in html


def test_csv_rejects_non_utf8_like_txt():
    """编码口径与 txt 一致：BOM + 无 BOM 的 UTF-8，其余 corrupt。"""
    from pumice.errors import ParseError
    from pumice.plugins.base import EngineContext
    from pumice.plugins.csv import parse_csv

    ctx = EngineContext(pages=None, format="csv")
    with pytest.raises(ParseError) as exc:
        parse_csv("名称,值\n甲,1\n".encode("gbk"), ctx)
    assert exc.value.code == "corrupt"
    # BOM 放行
    assert parse_csv("a,b\n1,2\n".encode("utf-8-sig"), ctx)[0].blocks


def test_csv_empty_file_is_empty_error():
    from pumice.errors import ParseError
    from pumice.plugins.base import EngineContext
    from pumice.plugins.csv import parse_csv

    ctx = EngineContext(pages=None, format="csv")
    with pytest.raises(ParseError) as exc:
        parse_csv(b"", ctx)
    assert exc.value.code == "empty"


def test_csv_overwide_row_is_truncated_and_reported():
    """超宽行截断要**结构化上报**（`truncate_reasons`），不能静默丢。"""
    from pumice.plugins.base import EngineContext
    from pumice.plugins.csv import parse_csv

    ctx = EngineContext(pages=None, format="csv")
    pages = parse_csv((",".join(["x"] * 2000) + "\n").encode(), ctx)
    assert "csv_row_too_wide" in pages[0].truncate_reasons
    assert pages[0].extra["pumice__csv__columns"] <= 1000


# ── M19：Markdown front matter ───────────────────────────────────────


def test_markdown_front_matter_is_stripped_not_parsed_as_body():
    """front matter 必须在 parse 之前剥掉——否则 `---` 是 thematic break、
    `key: value` 那些行会成正文段落，标题层级也乱。"""
    from pumice.plugins.base import EngineContext
    from pumice.plugins.markdown import parse_markdown

    ctx = EngineContext(pages=None, format="markdown")
    source = b"---\ntitle: My Doc\ntags: a, b\n---\n\n# Heading\n\nBody.\n"
    pages = parse_markdown(source, ctx)

    assert pages[0].extra.get("pumice__md__front_matter") == {
        "title": "My Doc",
        "tags": "a, b",
    }
    texts = [getattr(b, "text", "") for b in pages[0].blocks]
    assert not any("title:" in t for t in texts), f"front matter 漏进正文：{texts}"
    assert any("Heading" in t for t in texts), "正文要保留"


def test_markdown_unclosed_or_mid_document_dashes_are_not_front_matter():
    """未闭合 / 文档中间的 `---` 不是 front matter——宁可当正文，不猜。"""
    from pumice.plugins.markdown import _split_front_matter

    assert _split_front_matter("---\ntitle: x\n\n# H\n")[1] == {}
    assert _split_front_matter("# H\n\n---\n\nmore\n")[1] == {}
    assert _split_front_matter("# H\n\ntext\n")[1] == {}
    # 闭合的才剥
    assert _split_front_matter("---\na: 1\n---\nbody\n")[1] == {"a": "1"}


# ── M22 / M24：source_quality 与 reading_order ───────────────────────


def test_reading_order_matches_content_list_order(tmp_path):
    """`reading_order` 就是 `content[]` 的列表序——不重新排序。

    价值是让消费方不必自己反推（排序、diff、基准的 order_nid 都能直接读），
    **不是**修「列表序可能是错的」那个已知问题。
    """
    from pumice.kernel.runner import Kernel

    source = tmp_path / "order.txt"
    source.write_bytes(b"line1\nline2\nline3\n")
    result, _ = Kernel().parse("txt", "", source)
    order = result.extra["pumice__reading_order"]
    assert order == list(range(len(result.content)))


def test_source_quality_is_not_page_quality_grade(tmp_path):
    """`source_quality` 说的是「内容从哪条路径来」，不是结构健康度。

    `quality.py` 的 `PageQuality.grade`（poor/fair/good/excellent）量的是乱码率
    与边界断裂——两个语义混称会让消费方按错的维度过滤。
    """
    from pumice.kernel.runner import Kernel

    source = tmp_path / "q.txt"
    source.write_bytes(b"plain text\n")
    result, _ = Kernel().parse("txt", "", source)
    quality = result.extra["pumice__source_quality"]
    assert quality == "high", "第一档直读出内容 = high"
    assert quality in {"high", "medium", "low", "synthetic", "unknown"}


def test_source_quality_reflects_degradation_path():
    """四档判定只用路由已有信号：直读 / 升档 / 渲染后 OCR / OCR 兜底文本。"""
    import pumice.plugins.registry as registry
    from pumice.plugins.base import PageResult, PluginSpec, Tier
    from pumice.plugins.formats import FORMAT_BY_ID
    from pumice.router import route
    from pumice.schema import TextBlock

    def block(text: str) -> TextBlock:
        return TextBlock(page_number=0, text=text)

    scenarios = {
        "high": (
            [PageResult(0, (block("正文"),), "stub-a")],
            [PageResult(0, (block("正文"),), "stub-a")],
        ),
        "medium": (
            [PageResult(0, (), "stub-a", escalate=True)],
            [PageResult(0, (block("升档"),), "stub-b")],
        ),
        "synthetic": (
            [PageResult(0, (), "stub-a", escalate=True, fallback_blocks=(block("兜底"),))],
            [],
        ),
    }

    saved = {name: registry.PLUGINS.get(name) for name in ("stub-a", "stub-b")}
    saved_spec = FORMAT_BY_ID["txt"]
    try:
        for expected, tier_results in scenarios.items():
            for index, results in enumerate(tier_results):
                name = ("stub-a", "stub-b")[index]
                registry.PLUGINS[name] = PluginSpec(
                    name=name,
                    formats=frozenset({"txt"}),
                    license_id="MIT",
                    handler=lambda data, ctx, r=results: list(r),
                    egress=(),
                    capabilities=frozenset({"text_layer"}),
                )
            FORMAT_BY_ID["txt"] = FormatSpec(
                "txt",
                (".txt",),
                ("text/plain",),
                tuple(Tier(plugins=(n,)) for n in ("stub-a", "stub-b")[: len(tier_results)]),
            )
            outcome = route(b"x", "txt", "")
            assert outcome.result.content, f"{expected} 场景要有内容"
            assert outcome.result.extra["pumice__source_quality"] == expected
    finally:
        for name, spec in saved.items():
            if spec is None:
                registry.PLUGINS.pop(name, None)
            else:
                registry.PLUGINS[name] = spec
        FORMAT_BY_ID["txt"] = saved_spec


# ── M2：PDF 页标签 /PageLabels ───────────────────────────────────────


def _pdf_with_labels(nums: object, pages: int = 3) -> bytes:
    """造带 `/PageLabels` 数字树的 PDF（reportlab 出正文，pypdf 挂标签）。"""
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject
    from reportlab.pdfgen import canvas

    buf = BytesIO()
    sheet = canvas.Canvas(buf)
    for index in range(pages):
        sheet.drawString(72, 720, f"Page {index}")
        sheet.showPage()
    sheet.save()

    writer = PdfWriter(clone_from=PdfReader(BytesIO(buf.getvalue())))
    if nums is not None:
        tree = ArrayObject()
        for page_index, entry in nums:
            tree.append(NumberObject(page_index))
            tree.append(
                DictionaryObject({NameObject(k): v for k, v in entry.items()})
            )
        writer._root_object[NameObject("/PageLabels")] = DictionaryObject(
            {NameObject("/Nums"): tree}
        )
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def test_page_label_respects_document_page_labels():
    """前言用罗马数字、附录用 `1-1` 的文档，`page_label` 要跟文档走。

    此前恒为 `str(page_number + 1)`，消费方按标签引用页码全部对不上。
    """
    from pumice.plugins.base import EngineContext
    from pumice.plugins.pdf import parse_pdf_text

    data = _pdf_with_labels(
        [
            (0, {"/S": NameObject("/r")}),
            (2, {"/S": NameObject("/D"), "/St": NumberObject(1)}),
        ],
        pages=4,
    )
    pages = parse_pdf_text(data, EngineContext(pages=None, format="pdf"))
    labels = [page.blocks[0].page_label for page in pages if page.blocks]
    assert labels == ["i", "ii", "1", "2"]


def test_page_label_falls_back_when_absent_or_malformed():
    """无 `/PageLabels` 或畸形 `/Nums` → 回落 `str(page + 1)`，不抛异常。"""
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject

    from pumice.plugins.base import EngineContext
    from pumice.plugins.pdf import parse_pdf_text

    ctx = EngineContext(pages=None, format="pdf")
    plain = parse_pdf_text(_pdf_with_labels(None, pages=3), ctx)
    assert [p.blocks[0].page_label for p in plain if p.blocks] == ["1", "2", "3"]

    # 畸形：/Nums 的值不是字典
    reader = PdfReader(BytesIO(_pdf_with_labels([], pages=2)))
    writer = PdfWriter(clone_from=reader)
    writer._root_object[NameObject("/PageLabels")] = DictionaryObject(
        {NameObject("/Nums"): ArrayObject([NumberObject(0), NumberObject(5)])}
    )
    out = BytesIO()
    writer.write(out)
    pages = parse_pdf_text(out.getvalue(), ctx)
    assert [p.blocks[0].page_label for p in pages if p.blocks] == ["1", "2"]


def test_page_label_aligns_to_document_position_for_page_subset():
    """只请求后段页时，标签要按**全文档位置**取，不是按子集下标。

    `reader.page_labels` 给的是全文档列表；按子集重新从 0 数会把「附录第 1 页」
    标成「附录第 3 页」。
    """
    from pumice.plugins.base import EngineContext
    from pumice.plugins.pdf import parse_pdf_text

    data = _pdf_with_labels(
        [
            (0, {"/S": NameObject("/r")}),
            (2, {"/S": NameObject("/D"), "/St": NumberObject(1)}),
        ],
        pages=4,
    )
    pages = parse_pdf_text(data, EngineContext(pages=(2, 3), format="pdf"))
    assert [p.page_number for p in pages] == [2, 3]
    assert [p.blocks[0].page_label for p in pages] == ["1", "2"]


# ── M3：/Info 与 XMP ────────────────────────────────────────────────


def test_pdf_info_and_xmp_land_in_extra_without_merging():
    """两套元数据都读但**不合并**——同名字段可以不一致，以哪套为准是产品决定。"""
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import StreamObject
    from reportlab.pdfgen import canvas

    from pumice.plugins.pdf_labels import document_info

    buf = BytesIO()
    sheet = canvas.Canvas(buf)
    sheet.drawString(72, 720, "body")
    sheet.showPage()
    sheet.save()

    writer = PdfWriter(clone_from=PdfReader(BytesIO(buf.getvalue())))
    writer.add_metadata({"/Title": "Info标题", "/Author": "张", "/Producer": "pypdf"})
    xmp = (
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:title><rdf:Alt><rdf:li xml:lang="x-default">XMP标题</rdf:li>'
        "</rdf:Alt></dc:title>"
        "</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end=\"w\"?>"
    )
    stream = StreamObject()
    stream.set_data(xmp.encode("utf-8"))
    stream[NameObject("/Type")] = NameObject("/Metadata")
    stream[NameObject("/Subtype")] = NameObject("/XML")
    writer._root_object[NameObject("/Metadata")] = writer._add_object(stream)
    out = BytesIO()
    writer.write(out)

    info = document_info(out.getvalue())
    assert info["info"]["Title"] == "Info标题"
    assert info["info"]["Author"] == "张"
    # XMP 的 dc_title 是 `{语言: 文本}` 字典——规整成字符串
    assert info["xmp"]["dc_title"] == "XMP标题"
    assert info["info"]["Title"] != info["xmp"]["dc_title"], "两套不该被合并"


def test_pdf_info_absent_or_garbage_never_raises():
    """元数据是增量能力：读不到就整段省略，不阻断正文。"""
    from pumice.plugins.pdf_labels import document_info

    assert document_info(b"not a pdf") == {}


# ── M23：char_basis 是基底标识，凭据可校验 ──────────────────────────


def test_char_basis_is_basis_identifier_not_unit():
    """`char_basis` 说「偏移相对什么」，单位另有 `char_unit`（schema 2.0.0）。

    此前填的是单位 `utf16`，而各插件的基底根本不同（源文件 / 块拼接 / 页内），
    消费方拿到 `char_start=100` 无从判断它指哪里。
    """
    from pumice.plugins.base import EngineContext
    from pumice.plugins.txt import parse_txt

    pages = parse_txt(b"  alpha  \nbeta\n", EngineContext(pages=None, format="txt"))
    block = pages[0].blocks[0]
    assert block.char_basis == "source_text"
    assert block.char_unit == "utf16"


def test_basis_credential_lets_consumer_retrieve_block_text():
    """凭据的价值：`basis[start:end]` 能取回块文本，长度/sha 对得上。"""
    import hashlib

    from pumice.plugins.base import EngineContext
    from pumice.plugins.common import parsed_blocks_basis
    from pumice.plugins.html import parse_html

    pages = parse_html(
        b"<h1>T</h1><p>one</p><p>two</p>", EngineContext(pages=None, format="html")
    )
    blocks = [b for b in pages[0].blocks if b.char_start is not None]
    basis = parsed_blocks_basis([b.text for b in blocks])
    for block in blocks:
        assert basis[block.char_start : block.char_end] == block.text
        assert block.char_basis == "parsed_blocks"
        assert block.char_basis_length == len(basis.encode("utf-16-le")) // 2
        assert block.char_basis_sha256 == hashlib.sha256(
            basis.encode("utf-16-le")
        ).hexdigest()


def test_page_text_basis_is_per_page():
    """每页从 0 重新开始的插件，基底是**本页文本**（不是全文、不是拼接）。"""
    from pumice.plugins.ocr import _page_result

    page = _page_result(0, "  识别文本  ")
    block = page.blocks[0]
    assert block.char_basis == "page_text"
    assert block.char_start == 0
    assert block.char_basis_length == len(block.text.encode("utf-16-le")) // 2


def test_offset_without_basis_is_rejected():
    """没有基底的偏移是**不可用**的——构造时就要拒。

    此前 `char_basis` 填单位时这个约束没有意义（单位恒为 utf16），现在它是真约束。
    """
    from pydantic import ValidationError

    from pumice.schema import TextBlock

    with pytest.raises(ValidationError, match="char_basis"):
        TextBlock(page_number=0, text="x", char_start=0, char_end=1)
    with pytest.raises(ValidationError):
        TextBlock(
            page_number=0, text="x", char_start=0, char_end=1, char_basis="utf16"
        )


def test_blocks_without_offsets_get_no_credentials():
    """表格/图片块不带偏移时**不补凭据**——凭空补会让「凭据存在但偏移不可用」反过来。"""
    from io import BytesIO

    from docx import Document

    from pumice.plugins.base import EngineContext
    from pumice.plugins.office_docx import parse_docx

    doc = Document()
    doc.add_paragraph("正文")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "格"
    buf = BytesIO()
    doc.save(buf)

    pages = parse_docx(buf.getvalue(), EngineContext(pages=None, format="docx"))
    tables = [b for b in pages[0].blocks if b.type == "table"]
    assert tables, "要有表格块"
    assert tables[0].char_start is None
    assert tables[0].char_basis_length is None


def test_contract_gate_detects_deleted_enum_value():
    """契约门禁要能看见 `anyOf` 里的枚举值删除（major）。

    Pydantic 把 `Literal["utf16"] | None` 序列化成 `anyOf: [{const: ...}, {type: null}]`；
    此前 `_diff_schema` 不下钻 `anyOf`、`_diff_enum` 不认 `const`，major 变更会被
    静默放过。
    """
    from pumice.contract import Change, _diff_schema

    changes: list[Change] = []
    _diff_schema(
        "T.char_basis",
        {"anyOf": [{"const": "utf16", "type": "string"}, {"type": "null"}]},
        {
            "anyOf": [
                {"enum": ["source_text", "page_text"], "type": "string"},
                {"type": "null"},
            ]
        },
        changes,
        set(),
    )
    majors = [c for c in changes if c.level == "major"]
    assert any("utf16" in c.what for c in majors), (
        f"删除枚举值必须报 major，实际：{[(c.level, c.what) for c in changes]}"
    )


# ── M8：.xls / .ods 走 calamine 结构直读 ────────────────────────────


def _ods_bytes() -> bytes:
    """最小合法 ODS（ODF 1.2）。calamine 靠 mimetype 条目识别。"""
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"'
        ' manifest:version="1.2">'
        '<manifest:file-entry manifest:full-path="/" manifest:version="1.2"'
        ' manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        '<manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>'
        '<manifest:file-entry manifest:full-path="meta.xml" manifest:media-type="text/xml"/>'
        "</manifest:manifest>"
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content'
        ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
        ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
        ' xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"'
        ' xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"'
        ' office:version="1.2"><office:automatic-styles/><office:body>'
        "<office:spreadsheet>"
        '<table:table table:name="数据表">'
        "<table:table-row>"
        '<table:table-cell office:value-type="string"><text:p>表头</text:p></table:table-cell>'
        '<table:table-cell office:value-type="float" office:value="1"/>'
        "</table:table-row>"
        "<table:table-row>"
        '<table:table-cell office:value-type="string"><text:p>数据</text:p></table:table-cell>'
        '<table:table-cell office:value-type="float" office:value="2"/>'
        "</table:table-row>"
        "</table:table></office:spreadsheet></office:body></office:document-content>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-styles'
        ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' office:version="1.2"><office:styles/></office:document-styles>'
    )
    meta = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-meta'
        ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' office:version="1.2"><office:meta/></office:document-meta>'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "mimetype",
            "application/vnd.oasis.opendocument.spreadsheet",
            zipfile.ZIP_STORED,
        )
        archive.writestr("META-INF/manifest.xml", manifest)
        archive.writestr("content.xml", content)
        archive.writestr("styles.xml", styles)
        archive.writestr("meta.xml", meta)
    return out.getvalue()


def test_legacy_sheets_route_to_structural_direct_read():
    """`.xls` / `.ods` 首档是结构直读，不是 `_RENDER`（不启 LibreOffice）。

    此前走渲染档：转 PDF 后单元格边界没了，`TableBlock` 产不出来。
    """
    for extension, format_id in ((".xls", "xls"), (".ods", "ods")):
        assert format_for_extension(extension) == format_id
        first = FORMAT_BY_ID[format_id].tiers[0]
        assert first.plugins == ("office-legacy-sheet",), (
            f"{extension} 首档应走 calamine 直读，实际 {first.plugins}"
        )
        # 渲染档保留作兜底（加密等 calamine 读不了的情况）
        assert any(tier.converter for tier in FORMAT_BY_ID[format_id].tiers)


def test_ods_produces_a_table_block_without_soffice():
    from pumice.plugins.base import EngineContext
    from pumice.plugins.office_legacy_sheet import parse_legacy_sheet

    pages = parse_legacy_sheet(_ods_bytes(), EngineContext(pages=None, format="ods"))
    assert len(pages) == 1
    block = pages[0].blocks[0]
    assert block.type == "table", "ODS 必须产出 TableBlock，不是渲染出来的文本"
    assert "<td>表头</td>" in block.html
    assert "<td>数据</td>" in block.html
    # 如实标注：没有公式/批注/超链接的精细层
    assert pages[0].extra["engine__legacy_sheet"]["fine_layer"] is False


def test_legacy_sheet_rejects_garbage_without_crashing():
    from pumice.errors import ParseError
    from pumice.plugins.base import EngineContext
    from pumice.plugins.office_legacy_sheet import parse_legacy_sheet

    ctx = EngineContext(pages=None, format="xls")
    for payload in (b"not a spreadsheet at all", b""):
        with pytest.raises(ParseError) as exc:
            parse_legacy_sheet(payload, ctx)
        assert exc.value.code == "corrupt"


# ── M12：docProps 三格式共用 ────────────────────────────────────────


def test_docprops_read_from_docx_pptx_and_xlsx():
    """OOXML 三格式的 docProps 部件结构完全相同，共用 `common.docprops`。"""
    from io import BytesIO

    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation

    from pumice.plugins.base import EngineContext
    from pumice.plugins.office_docx import parse_docx
    from pumice.plugins.office_pptx import parse_pptx
    from pumice.plugins.office_xlsx import parse_xlsx

    ctx = EngineContext(pages=None, format="x")

    doc = Document()
    doc.add_paragraph("正文")
    doc.core_properties.title = "文档标题"
    doc.core_properties.author = "张三"
    buf = BytesIO()
    doc.save(buf)
    props = parse_docx(buf.getvalue(), ctx)[0].extra.get("engine__docprops")
    assert props["title"] == "文档标题"
    assert props["creator"] == "张三"

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "T"
    deck.core_properties.title = "演示标题"
    deck.core_properties.author = "李四"
    buf = BytesIO()
    deck.save(buf)
    props = parse_pptx(buf.getvalue(), ctx)[0].extra.get("engine__docprops")
    assert props["title"] == "演示标题"
    assert props["creator"] == "李四"

    # xlsx 走既有位置 `engine__xlsx.properties`（委托 common.docprops）
    book = Workbook()
    book.active["A1"] = "x"
    book.properties.title = "表标题"
    book.properties.creator = "王五"
    buf = BytesIO()
    book.save(buf)
    props = parse_xlsx(buf.getvalue(), ctx)[0].extra["engine__xlsx"]["properties"]
    assert props["title"] == "表标题"
    assert props["creator"] == "王五"


def test_docprops_omits_empty_fields():
    """空字段不写入——消费方要能分辨「没有这个属性」与「属性是空字符串」。"""
    import zipfile as zf

    from pumice.plugins.common import docprops

    empty = io.BytesIO()
    with zf.ZipFile(empty, "w") as archive:
        archive.writestr("docProps/core.xml", '<?xml version="1.0"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"/>')
    with zf.ZipFile(empty) as archive:
        assert docprops(archive) == {}


# ── M5：DOCX 修订跟踪 ───────────────────────────────────────────────


def _docx_with_revisions() -> bytes:
    """造带 `w:ins` / `w:del` 的 DOCX（含一个整段被删的段落）。"""
    from io import BytesIO

    from docx import Document
    from docx.oxml.ns import qn
    from lxml import etree

    doc = Document()
    doc.add_paragraph("普通段落")
    paragraph = doc.add_paragraph()._p

    ins = etree.SubElement(paragraph, qn("w:ins"))
    ins.set(qn("w:id"), "1")
    ins.set(qn("w:author"), "张三")
    ins.set(qn("w:date"), "2026-01-01T10:00:00Z")
    run = etree.SubElement(ins, qn("w:r"))
    etree.SubElement(run, qn("w:t")).text = "插入的内容"

    dele = etree.SubElement(paragraph, qn("w:del"))
    dele.set(qn("w:id"), "2")
    dele.set(qn("w:author"), "李四")
    dele.set(qn("w:date"), "2026-01-02T11:00:00Z")
    run2 = etree.SubElement(dele, qn("w:r"))
    etree.SubElement(run2, qn("w:delText")).text = "删除的内容"

    # 整段被删：正文里只剩 delText
    deleted_only = doc.add_paragraph()._p
    dele2 = etree.SubElement(deleted_only, qn("w:del"))
    dele2.set(qn("w:id"), "3")
    dele2.set(qn("w:author"), "王五")
    run3 = etree.SubElement(dele2, qn("w:r"))
    etree.SubElement(run3, qn("w:delText")).text = "整段删除"

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_docx_revisions_land_in_extra_not_core_schema():
    """插入与删除都可见，正文口径不变（接受修订后的视图）。

    此前 `_text_of` 跳过 `w:delText`、插入文本混进普通正文——消费方拿到的文档
    像是「本来就这样」，无从知道它被改过。落 `extra` 不进核心 schema：修订是
    审阅痕迹，不是 RAG 检索单元。
    """
    from pumice.plugins.base import EngineContext
    from pumice.plugins.office_docx import parse_docx

    pages = parse_docx(
        _docx_with_revisions(), EngineContext(pages=None, format="docx")
    )
    texts = [b.text for b in pages[0].blocks if b.type == "text"]
    assert "普通段落" in texts
    assert "插入的内容" in texts, "插入的文本照常进正文块"
    assert "删除的内容" not in texts, "删除的文本不进正文（接受修订后的视图）"

    revisions = pages[0].extra["pumice__revisions"]
    kinds = {
        item["kind"] for items in revisions.values() for item in items
    }
    assert kinds == {"insert", "delete"}

    # 整段被删：没有正文块可挂，记到 -1 兜底槽，否则会静默消失
    assert "-1" in revisions
    deleted_only = revisions["-1"]
    assert deleted_only[0]["text"] == "整段删除"
    assert deleted_only[0]["author"] == "王五"
    assert deleted_only[0]["date"] is None, "缺 date 属性给 None，不猜"

    # 有正文块的段落：修订挂在该块下标上
    assert "1" in revisions
    assert {item["kind"] for item in revisions["1"]} == {"insert", "delete"}


def test_docx_without_revisions_has_no_revisions_key():
    from io import BytesIO

    from docx import Document

    from pumice.plugins.base import EngineContext
    from pumice.plugins.office_docx import parse_docx

    doc = Document()
    doc.add_paragraph("干净文档")
    buf = BytesIO()
    doc.save(buf)
    pages = parse_docx(buf.getvalue(), EngineContext(pages=None, format="docx"))
    assert "pumice__revisions" not in pages[0].extra


# ── M1：PDF 业务保真 8 类 ───────────────────────────────────────────


def _pdf_with_fidelity() -> bytes:
    """造带 outline / 批注 / AcroForm / 附件 / 签名 / JS / Tagged 的 PDF。"""
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import (
        ArrayObject,
        DictionaryObject,
        TextStringObject,
    )
    from reportlab.pdfgen import canvas

    buf = BytesIO()
    sheet = canvas.Canvas(buf)
    for index in range(3):
        sheet.drawString(72, 720, f"Page {index}")
        sheet.showPage()
    sheet.save()

    writer = PdfWriter(clone_from=PdfReader(BytesIO(buf.getvalue())))
    top = writer.add_outline_item("第一章", 0)
    writer.add_outline_item("1.1 节", 1, parent=top)

    annot = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Text"),
            NameObject("/Contents"): TextStringObject("批注内容"),
            NameObject("/T"): TextStringObject("批注者"),
            NameObject("/Rect"): ArrayObject(
                [
                    NumberObject(100),
                    NumberObject(700),
                    NumberObject(200),
                    NumberObject(720),
                ]
            ),
        }
    )
    writer.pages[0][NameObject("/Annots")] = ArrayObject([writer._add_object(annot)])

    field = DictionaryObject(
        {
            NameObject("/FT"): NameObject("/Tx"),
            NameObject("/T"): TextStringObject("姓名"),
            NameObject("/V"): TextStringObject("已填"),
            NameObject("/Ff"): NumberObject(0),
        }
    )
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject(
        {
            NameObject("/Fields"): ArrayObject([writer._add_object(field)]),
            NameObject("/SigFlags"): NumberObject(3),
        }
    )
    writer.add_attachment("note.txt", b"attachment bytes")
    writer._root_object[NameObject("/StructTreeRoot")] = DictionaryObject({})
    writer._root_object[NameObject("/OpenAction")] = DictionaryObject(
        {NameObject("/S"): NameObject("/JavaScript")}
    )
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def test_pdf_fidelity_reads_all_classes_into_extra():
    """8 类保真落 `extra.engine__pdf_fidelity`，不进 `content[]`。

    批注与表单字段进 `content[]` 会被当成正文切 chunk——保真是文档属性，不是
    RAG 检索单元，所以不新增 `ContentOrigin` 值。
    """
    from pumice.plugins.pdf_fidelity import document_fidelity

    fidelity = document_fidelity(_pdf_with_fidelity())

    assert [item["title"] for item in fidelity["outline"]] == ["第一章", "1.1 节"]
    assert [item["level"] for item in fidelity["outline"]] == [0, 1]
    assert fidelity["outline"][0]["page"] == 0

    note = fidelity["annotations"]["0"][0]
    assert note["kind"] == "note"
    assert note["contents"] == "批注内容"
    assert note["author"] == "批注者"
    # rect 是 PDF 用户空间点值，未归一化（与 BBox 的 0..1 口径不同）
    assert note["rect"] == [100.0, 700.0, 200.0, 720.0]

    assert fidelity["form_fields"]["姓名"]["value"] == "已填"
    # 附件只给文件名与字节数，不出字节（NFR-SEC-8）
    assert fidelity["attachments"] == [{"name": "note.txt", "bytes": 16}]

    flags = fidelity["flags"]
    assert flags["has_signature"] is True
    assert flags["tagged"] is True
    assert flags["open_action"] == "/JavaScript"
    # OpenAction 里的 JS 也是 JS——只看 /Names/JavaScript 会漏掉「打开即执行」
    assert flags["has_javascript"] is True
    assert flags["linearized"] is False


def test_pdf_fidelity_never_raises_on_plain_or_garbage():
    """保真是增量能力：朴素 PDF 只报全 False 的标志，垃圾输入返回空。"""
    from io import BytesIO

    from reportlab.pdfgen import canvas

    from pumice.plugins.pdf_fidelity import document_fidelity

    buf = BytesIO()
    sheet = canvas.Canvas(buf)
    sheet.drawString(72, 720, "plain")
    sheet.showPage()
    sheet.save()

    plain = document_fidelity(buf.getvalue())
    assert plain["flags"]["has_signature"] is False
    assert plain["flags"]["tagged"] is False
    assert "outline" not in plain
    assert "annotations" not in plain

    assert document_fidelity(b"not a pdf") == {}


def test_pdf_fidelity_annotations_respect_page_subset():
    """只请求部分页时，批注按请求的页取（不是全文档）。"""
    from pumice.plugins.pdf_fidelity import document_fidelity

    data = _pdf_with_fidelity()
    assert "0" in document_fidelity(data)["annotations"]
    # 页 1 没有批注
    assert "0" not in document_fidelity(data, pages=(1,)).get("annotations", {})
