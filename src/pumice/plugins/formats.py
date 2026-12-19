"""格式表：格式 → 有序档位（降级链）（ADR-002 引擎解耦）。

档位顺序照 ADR-005 的分层路由：文本层 → OCR。跨档才升档，同档内的插件是
同一能力的多个实现（PDF 文本层有 pypdf 与 poppler 两个实现）。

Office 一律结构直读为第一跳，渲染识别只作显式降级（ADR-002 Office 约束）。

格式识别看内容，不看扩展名：扩展名只用来缩小候选范围，最终结论由魔数或
容器结构给出（NFR-SEC-3）。
"""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

from pumice.plugins.base import FormatSpec, Tier

# 文本层：两个实现，先 pypdf 后 poppler
_TEXT = Tier(plugins=("pdf-inspector", "pdf-text", "pdftotext"))
# OCR 层：图片直识；PDF 要栅格化，栅格化依赖 poppler，单独成档
# RapidOCR 排在前面：它的中文精度明显高于 Tesseract（OmniDocBench 编辑距离
# 0.055 vs 0.551）。它是例外组件，默认不在能力池里，路由会直接跳过到
# Tesseract——所以这个顺序在默认栈与例外栈下都对。
_OCR = Tier(plugins=("rapidocr", "tesseract"))
_OCR_PDF = Tier(plugins=("rapidocr-pdf", "tesseract-pdf"))
# GPU OCR 层：转发到本机常驻的 GPU 服务（Tesseract 精度不够时的高保真档）。
# 默认不加载——没开 PUMICE_ENABLE_GPU 时这一档整档跳过，退回 Tesseract。
_OCR_GPU = Tier(plugins=("gpu-ocr",))
# 深度解析层：MinerU 服务端做版面分析与表格识别。OCR 拿不到结构时的兜底。
# 默认不加载——要显式设 PUMICE_MINERU_URL 指向客户既有的 MinerU 部署。
_MINERU = Tier(plugins=("mineru",))
# 渲染层：先经 LibreOffice 转 PDF，再走文本层
_RENDER = Tier(plugins=("pdf-inspector", "pdf-text", "pdftotext"), converter="soffice-pdf")

_OFFICE_MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

_ODF_MIME_FORMATS = {
    "application/vnd.oasis.opendocument.text": "odt",
    "application/vnd.oasis.opendocument.spreadsheet": "ods",
    "application/vnd.oasis.opendocument.presentation": "odp",
    "application/epub+zip": "epub",
}

# MHTML 是 MIME 邮件存档，头部字段大小写不定，按小写关键字认
_MHTML_MARKERS = (
    b"mime-version:",
    b"content-type: multipart/related",
    b"content-type: text/html",
)


def _container_kind(data: bytes) -> str | None:
    """压缩容器格式的实际类型。认不出返回 None。"""
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            names = set(archive.namelist())
            if "word/document.xml" in names:
                return "docx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if any(name.startswith("ppt/") for name in names):
                return "pptx"
            if "mimetype" in names:
                mimetype = archive.read("mimetype").decode("ascii", "ignore").strip()
                return _ODF_MIME_FORMATS.get(mimetype)
    except (zipfile.BadZipFile, KeyError, OSError, UnicodeDecodeError):
        return None
    return None


def _container_verify(format_id: str):
    def _verify(data: bytes) -> bool:
        return _container_kind(data) == format_id

    return _verify


def _verify_mhtml(data: bytes) -> bool:
    head = data[:1024].lower()
    return any(marker in head for marker in _MHTML_MARKERS)


def _verify_webp(data: bytes) -> bool:
    return data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def _magic_ok(magic: tuple[bytes, ...], data: bytes) -> bool:
    return any(data.startswith(sig) for sig in magic)


FORMATS: tuple[FormatSpec, ...] = (
    FormatSpec(
        "pdf",
        (".pdf",),
        ("application/pdf",),
        (_TEXT, _OCR_PDF, _MINERU),
        magic=(b"%PDF-",),
    ),
    FormatSpec(
        "docx",
        (".docx",),
        (_OFFICE_MIME["docx"],),
        (Tier(plugins=("office-docx",)), _RENDER, _OCR_PDF),
        verify=_container_verify("docx"),
    ),
    FormatSpec(
        "pptx",
        (".pptx",),
        (_OFFICE_MIME["pptx"],),
        (Tier(plugins=("office-pptx",)), _RENDER, _OCR_PDF),
        verify=_container_verify("pptx"),
    ),
    # 表格只走结构直读：渲染成 PDF 会丢表格结构，页语义也对不齐
    FormatSpec(
        "xlsx",
        (".xlsx",),
        (_OFFICE_MIME["xlsx"],),
        (Tier(plugins=("office-xlsx",)),),
        verify=_container_verify("xlsx"),
    ),
    FormatSpec(
        "doc",
        (".doc",),
        ("application/msword",),
        (_RENDER, _OCR_PDF),
        magic=(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ),
    FormatSpec(
        "rtf",
        (".rtf",),
        ("application/rtf",),
        (_RENDER, _OCR_PDF),
        magic=(b"{\\rtf",),
    ),
    FormatSpec(
        "odt",
        (".odt",),
        ("application/vnd.oasis.opendocument.text",),
        (_RENDER, _OCR_PDF),
        verify=_container_verify("odt"),
    ),
    FormatSpec(
        "ods",
        (".ods",),
        ("application/vnd.oasis.opendocument.spreadsheet",),
        (_RENDER, _OCR_PDF),
        verify=_container_verify("ods"),
    ),
    FormatSpec(
        "odp",
        (".odp",),
        ("application/vnd.oasis.opendocument.presentation",),
        (_RENDER, _OCR_PDF),
        verify=_container_verify("odp"),
    ),
    FormatSpec(
        "epub",
        (".epub",),
        ("application/epub+zip",),
        (_RENDER, _OCR_PDF),
        verify=_container_verify("epub"),
    ),
    FormatSpec(
        "mhtml",
        (".mhtml", ".mht"),
        ("message/rfc822",),
        (Tier(plugins=("mhtml",)),),
        verify=_verify_mhtml,
    ),
    FormatSpec(
        "txt",
        (".txt", ".md", ".markdown", ".text", ".log", ".csv"),
        ("text/plain", "text/markdown", "text/csv"),
        (Tier(plugins=("plain-text",)),),
    ),
    FormatSpec(
        "png",
        (".png",),
        ("image/png",),
        (_OCR, _OCR_GPU),
        magic=(b"\x89PNG\r\n\x1a\n",),
    ),
    FormatSpec(
        "jpg",
        (".jpg", ".jpeg"),
        ("image/jpeg",),
        (_OCR, _OCR_GPU),
        magic=(b"\xff\xd8\xff",),
    ),
    FormatSpec(
        "gif",
        (".gif",),
        ("image/gif",),
        (_OCR, _OCR_GPU),
        magic=(b"GIF87a", b"GIF89a"),
    ),
    FormatSpec(
        "bmp",
        (".bmp",),
        ("image/bmp",),
        (_OCR, _OCR_GPU),
        magic=(b"BM",),
    ),
    FormatSpec(
        "tiff",
        (".tiff", ".tif"),
        ("image/tiff",),
        (_OCR, _OCR_GPU),
        magic=(b"II*\x00", b"MM\x00*"),
    ),
    FormatSpec(
        "webp",
        (".webp",),
        ("image/webp",),
        (_OCR, _OCR_GPU),
        verify=_verify_webp,
    ),
)

FORMAT_BY_ID: dict[str, FormatSpec] = {spec.format_id: spec for spec in FORMATS}


def _build_extension_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for spec in FORMATS:
        for extension in spec.extensions:
            owner = index.get(extension)
            if owner is not None and owner != spec.format_id:
                raise ValueError(
                    f"扩展名 {extension!r} 被 {owner!r} 与 {spec.format_id!r} 同时声明"
                )
            index[extension] = spec.format_id
    return index


FORMAT_BY_EXTENSION: dict[str, str] = _build_extension_index()


def format_for_extension(extension: str) -> str | None:
    """扩展名 → 格式 id。识别不出返回 None。"""
    return FORMAT_BY_EXTENSION.get(extension.lower())


def detect_format(file_name: str, data: bytes) -> str | None:
    """识别上传内容的格式 id。识别不出返回 None。

    扩展名与内容不一致时以内容为准——扩展名只是一条线索（NFR-SEC-3）。
    """
    suffix = Path(file_name).suffix.lower()
    format_id = format_for_extension(suffix)
    if format_id is not None and _content_matches(FORMAT_BY_ID[format_id], data):
        return format_id
    return _detect_by_content(data)


def _content_matches(spec: FormatSpec, data: bytes) -> bool:
    if spec.verify is not None:
        return spec.verify(data)
    if not spec.magic:
        return True  # 文本类格式：内容校验交给解析器
    return _magic_ok(spec.magic, data)


def _detect_by_content(data: bytes) -> str | None:
    kind = _container_kind(data)
    if kind is not None:
        return kind
    for spec in FORMATS:
        if spec.magic and _magic_ok(spec.magic, data):
            return spec.format_id
    if _verify_mhtml(data):
        return "mhtml"
    return None
