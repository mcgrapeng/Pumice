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

# 第一档：深度解析（首选）+ 本地文本层（兜底），两者同档互备。
# MinerU 在前：它做版面分析 + 表格识别 + OCR 一体（hybrid-engine），
# 排在首位不是精度偏好，是行业共识——Docling（IBM，MIT）的标准 PDF 管线
# 总是先跑版面模型与表格模型、OCR 才按需；Unstructured 的 auto 策略两档
# 都做版面分析；Marker 同理。没有一家在「文本层够」时跳过结构分析，因为
# 裸文本提取会丢多栏阅读顺序、表格结构、图片与标题的归属、页眉页脚与
# 正文的区分。file-parser-api 的「PDF-only-MinerU 硬规则」与此一致。
#
# 同档而非独立档：路由器只把「第 1 档及以后」标为 degraded。同档意味着
# MinerU 没部署时静默落到 pdf-inspector（不算降级，因为能力等价）；真正
# 升到 OCR 档才标 degraded。file-parser-api 的 PDF 无任何降级路径，
# MinerU 挂了整份 PDF 无兜底——那正是 Pumice 要保留的增量。
_PDF_TIER = Tier(plugins=("mineru", "pdf-inspector", "pdf-text", "pdftotext"))
# OCR 层：图片直识；PDF 要栅格化，栅格化依赖 poppler，单独成档
# RapidOCR 排在前面：中文精度明显高于 Tesseract（OmniDocBench 归一化编辑
# 距离 0.055 vs 0.551）。但它是许可例外组件——默认不在能力池里，路由会
# 跳过它直接到 Tesseract。客户点名加载后，它自动成为首选。
#
# 引擎选型参考 Docling 的实测（docling.org，4 vCPU 无 GPU，扫描件）：
# 英文排版页 Tesseract 更快更准（4.6s/页、96.1% 词召回 vs RapidOCR
# onnxruntime 5.2s/页、93.3%）；中文场景反过来（RapidOCR 用 PP-OCRv6）。
# Docling 的 `auto` 引擎顺序是 ocrmac → Nemotron(CUDA) → RapidOCR →
# EasyOCR → RapidOCR(PyTorch)，Tesseract 永不被自动选中。
_OCR = Tier(plugins=("rapidocr", "tesseract"))
_OCR_PDF = Tier(plugins=("rapidocr-pdf", "tesseract-pdf"))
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
        (_PDF_TIER, _OCR_PDF),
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
        (".txt", ".text", ".log", ".csv"),
        ("text/plain", "text/csv"),
        (Tier(plugins=("plain-text",)),),
    ),
    FormatSpec(
        "markdown",
        (".md", ".markdown", ".mdown", ".mkd"),
        ("text/markdown",),
        (Tier(plugins=("markdown", "plain-text")),),
    ),
    FormatSpec(
        "png",
        (".png",),
        ("image/png",),
        (_OCR,),
        magic=(b"\x89PNG\r\n\x1a\n",),
    ),
    FormatSpec(
        "jpg",
        (".jpg", ".jpeg"),
        ("image/jpeg",),
        (_OCR,),
        magic=(b"\xff\xd8\xff",),
    ),
    FormatSpec(
        "gif",
        (".gif",),
        ("image/gif",),
        (_OCR,),
        magic=(b"GIF87a", b"GIF89a"),
    ),
    FormatSpec(
        "bmp",
        (".bmp",),
        ("image/bmp",),
        (_OCR,),
        magic=(b"BM",),
    ),
    FormatSpec(
        "tiff",
        (".tiff", ".tif"),
        ("image/tiff",),
        (_OCR,),
        magic=(b"II*\x00", b"MM\x00*"),
    ),
    FormatSpec(
        "webp",
        (".webp",),
        ("image/webp",),
        (_OCR,),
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
