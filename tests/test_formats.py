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
LEGACY_FORMATS = ("doc", "rtf", "odt", "ods", "odp", "epub")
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

    合法成员有四类：默认栈里的、许可例外通道里的、GPU 登记过的、外部
    服务登记过的（复用客户既有部署）。后三类默认都不进能力池——但必须
    在白名单里登记在案，否则降级链上会挂着来路不明的插件名。
    """
    spec: FormatSpec = FORMAT_BY_ID[format_id]
    assert spec.tiers, f"{format_id} 没有降级链"
    whitelist = load_whitelist()
    registered = (
        frozenset(whitelist.exception)
        | frozenset(whitelist.gpu_plugins)
        | frozenset(whitelist.external_services)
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
