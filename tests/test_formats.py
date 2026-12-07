"""格式覆盖矩阵（M2 验收：逐格有测试）。

矩阵的每一格都要能被识别、被路由到已注册的引擎，并且内容说了算——
扩展名只是线索（NFR-SEC-3）。
"""

from __future__ import annotations

import io
import zipfile

import pytest

from pumice.plugins.base import FormatSpec
from pumice.plugins.formats import (
    FORMATS,
    FORMAT_BY_ID,
    detect_format,
    format_for_extension,
)
from pumice.plugins.registry import PLUGINS, load_modules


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


@pytest.mark.parametrize(
    ("format_id", "file_name", "payload"),
    CELLS,
    ids=[cell[0] for cell in CELLS],
)
def test_matrix_cell_has_registered_chain(format_id, file_name, payload):
    """每一格的降级链都指向已注册的插件，且插件认这个格式。"""
    spec: FormatSpec = FORMAT_BY_ID[format_id]
    assert spec.tiers, f"{format_id} 没有降级链"
    target = spec.format_id
    for tier in spec.tiers:
        if tier.converter:
            converter = PLUGINS.get(tier.converter)
            assert converter is not None, f"{format_id} 的转换器 {tier.converter} 未注册"
            assert converter.converter is not None
            target = converter.output_format or spec.format_id
        assert tier.plugins, f"{format_id} 有空档位"
        for name in tier.plugins:
            plugin = PLUGINS.get(name)
            assert plugin is not None, f"{format_id} 的插件 {name} 未注册"
            assert target in plugin.formats, f"{name} 不支持 {target}"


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
