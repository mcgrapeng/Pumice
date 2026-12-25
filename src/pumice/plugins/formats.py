"""格式表：格式 → 有序档位（降级链）（ADR-002 引擎解耦）。

档位顺序照 ADR-005 的分层路由：文本层 → OCR。跨档才升档，同档内的插件是
同一能力的多个实现（PDF 文本层有 pypdf 与 poppler 两个实现）。

Office 一律结构直读为第一跳，渲染识别只作显式降级（ADR-002 Office 约束）。

格式识别看内容，不看扩展名：扩展名只用来缩小候选范围，最终结论由魔数或
容器结构给出（NFR-SEC-3）。
"""

from __future__ import annotations

import os
import zipfile
from dataclasses import replace as _replace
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

#: PDF 首档引擎顺序可用环境变量覆盖（逗号分隔）。默认是 MinerU 在首位的
#: 上面那条。客户只装了一个引擎、或想临时把本地文本层提到前面的，设它就行：
#:   PUMICE_PDF_ENGINES=pdf-inspector,pdf-text,mineru
#: 只改**顺序**，不改档位归属——MinerU 与文本层仍在同一档（没部署 MinerU
#: 时静默落到下一引擎，不标 degraded，见上方注释）。
ENV_PDF_ENGINES = "PUMICE_PDF_ENGINES"


def _pdf_tier() -> Tier:
    """PDF 首档。默认值就是 `_PDF_TIER`；环境变量能改顺序。"""
    raw = os.environ.get(ENV_PDF_ENGINES, "").strip()
    if not raw:
        return _PDF_TIER
    plugins = tuple(part.strip() for part in raw.split(",") if part.strip())
    return Tier(plugins=plugins or _PDF_TIER.plugins)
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


#: OLE2 复合文档里的流名 → 格式。Word 是 WordDocument，Excel 是 Workbook/Book，
#: PowerPoint 是 PowerPoint Document。只看 OLE2 头分不出这三者——必须看流名。
_OLE2_STREAMS = (
    ("powerpoint document", "ppt"),
    ("workbook", "xls"),
    ("book", "xls"),
    ("worddocument", "doc"),
)


def _ole2_kind(data: bytes) -> str | None:
    """OLE2 复合文档的实际类型。认不出返回 None。"""
    try:
        import olefile
    except ImportError:  # olefile 是运行期依赖，缺了就退回粗粒度判定
        return "doc"
    try:
        if not olefile.isOleFile(BytesIO(data)):
            return "doc"
        with olefile.OleFileIO(BytesIO(data)) as compound:
            names = {str(entry[0]).lower() for entry in compound.listdir(streams=True) if entry}
    except Exception:  # noqa: BLE001 - 结构损坏时退回 Word 判定
        return "doc"
    for stream, format_id in _OLE2_STREAMS:
        if stream in names:
            return format_id
    return "doc"


#: OOXML 加密容器的标志部件：加密后原部件全部消失，只剩这两个。
_OOXML_ENCRYPTED_PARTS = ("encryptioninfo", "encryptedpackage")


def is_encrypted_container(data: bytes) -> bool:
    """加密文档嗅探（NFR-AVL-8）。

    - OOXML：ZIP 里只有 `EncryptionInfo` + `EncryptedPackage`，没有 document.xml。
    - OLE2：`EncryptionInfo` 流存在（或 `WordDocument` 缺失但结构是 OLE2）。
    PDF 有自己的 `_detect_encrypted`（`pdf_inspector.py`），不在这里判。

    加密文档必须报 `encrypted`（422），不能落到 `unsupported`（415）或
    `corrupt`——「打不开因为要口令」和「格式不支持」是两种完全不同的排障
    方向（research/16 §2.5-5）。
    """
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(BytesIO(data)) as archive:
                names = {name.lower() for name in archive.namelist()}
        except (zipfile.BadZipFile, OSError):
            return False
        return all(part in names for part in _OOXML_ENCRYPTED_PARTS)
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        try:
            import olefile
        except ImportError:
            return False
        try:
            with olefile.OleFileIO(BytesIO(data)) as compound:
                names = {str(entry[0]).lower() for entry in compound.listdir(streams=True) if entry}
        except Exception:  # noqa: BLE001 - 结构损坏按未加密处理
            return False
        return "encryptioninfo" in names or "encryptedpackage" in names
    return False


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
        (_pdf_tier(), _OCR_PDF),
        magic=(b"%PDF-",),
    ),
    FormatSpec(
        "docx",
        # 宏启用 OOXML（.docm/.xlsm/.pptm）与普通 OOXML 同容器、同解析路径，
        # 只是多了 VBA 部件——不单独开格式 id，但扩展名要声明，否则
        # `format_for_extension('.docm')` 返回 None、入口当未知格式拒掉。
        (".docx", ".docm"),
        (_OFFICE_MIME["docx"], "application/vnd.ms-word.document.macroenabled.12"),
        (Tier(plugins=("office-docx",)), _RENDER, _OCR_PDF),
        verify=_container_verify("docx"),
    ),
    FormatSpec(
        "pptx",
        (".pptx", ".pptm", ".ppsm"),
        (
            _OFFICE_MIME["pptx"],
            "application/vnd.ms-powerpoint.presentation.macroenabled.12",
            "application/vnd.ms-powerpoint.slideshow.macroenabled.12",
        ),
        (Tier(plugins=("office-pptx",)), _RENDER, _OCR_PDF),
        verify=_container_verify("pptx"),
    ),
    # 表格只走结构直读：渲染成 PDF 会丢表格结构，页语义也对不齐
    FormatSpec(
        "xlsx",
        (".xlsx", ".xlsm"),
        (_OFFICE_MIME["xlsx"], "application/vnd.ms-excel.sheet.macroenabled.12"),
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
    # 老 Excel/PowerPoint 与 .doc 共用 OLE2 头——靠流名区分（见 _ole2_kind），
    # 以前都归到 doc，结果 `.xls` 被当 Word 渲染（research/16 §2.5-4）。
    # `.xls` 走结构直读（research/19 M8）：calamine 认 BIFF8，产出 `TableBlock`。
    # 此前走 `_RENDER`——LibreOffice 转 PDF 后单元格边界没了，表格结构全丢。
    # `_RENDER` 留作兜底：calamine 读不了的（比如加密）仍能渲染出文本。
    FormatSpec(
        "xls",
        (".xls",),
        ("application/vnd.ms-excel",),
        (Tier(plugins=("office-legacy-sheet",)), _RENDER, _OCR_PDF),
        magic=(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ),
    FormatSpec(
        "ppt",
        (".ppt",),
        ("application/vnd.ms-powerpoint",),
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
    # `.ods` 同样走 calamine（M8）：ODF 是 ZIP，calamine 靠 mimetype 条目识别。
    FormatSpec(
        "ods",
        (".ods",),
        ("application/vnd.oasis.opendocument.spreadsheet",),
        (Tier(plugins=("office-legacy-sheet",)), _RENDER, _OCR_PDF),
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
    # HTML：baseline 的 TxtParser 接 text/html（research/16 §3.3 记的缺口）。
    # 走 plain-text 档（渲染成文本），不做 DOM 结构解析。
    FormatSpec(
        "html",
        (".html", ".htm"),
        ("text/html",),
        (Tier(plugins=("html", "plain-text")),),
    ),
    FormatSpec(
        "txt",
        (".txt", ".text", ".log"),
        ("text/plain",),
        (Tier(plugins=("plain-text",)),),
    ),
    # CSV 独立成格式（research/19 M15）。此前归在 `txt` 里走 `plain-text`，
    # 按行切块——逗号分隔值连在一起，消费方拿不到行列结构，「表头 + 单元格」
    # 的对应关系全丢。
    FormatSpec(
        "csv",
        (".csv",),
        ("text/csv",),
        (Tier(plugins=("csv", "plain-text")),),
    ),
    FormatSpec(
        "markdown",
        (".md", ".markdown", ".mdown", ".mkd"),
        ("text/markdown",),
        (Tier(plugins=("markdown", "plain-text")),),
    ),
    # 结构化文本格式（research/19 M14）。此前 `format_for_extension` 对这五个
    # 扩展名全返回 None——上传直接被拒，连纯文本内容都拿不到。
    #
    # JSON / JSONL / NDJSON / YAML 走 `plain-text` 档：它们本来就是文本，按行
    # 切块对 RAG 检索是够的（要结构化得解析语法，那是另一个功能）。
    #
    # XML 单独走 `xml` 插件：它必须过 `parse_xml_bytes` 的实体/深度/大小闸
    # （NFR-LIM-8 / NFR-SEC-9）。裸当文本切会绕过这些闸——`<!ENTITY>` 声明
    # 在文本层面完全合法，交给 lxml 就可能触发实体展开。
    FormatSpec(
        "json",
        (".json",),
        ("application/json",),
        (Tier(plugins=("plain-text",)),),
    ),
    FormatSpec(
        "jsonl",
        (".jsonl", ".ndjson"),
        ("application/x-ndjson", "application/jsonl"),
        (Tier(plugins=("plain-text",)),),
    ),
    FormatSpec(
        "yaml",
        (".yaml", ".yml"),
        ("application/yaml", "text/yaml"),
        (Tier(plugins=("plain-text",)),),
    ),
    FormatSpec(
        "xml",
        (".xml",),
        ("application/xml", "text/xml"),
        # 不设 `plain-text` 兜底：兜底会绕过实体/深度闸，比失败更糟。
        # lxml 是硬依赖（在 requirements.lock.txt），缺了是部署问题，该报错。
        (Tier(plugins=("xml",)),),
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


def register_format(spec: FormatSpec) -> None:
    """注册或替换一个格式规格（外部插件包用）。

    格式表原本是静态元组 + 导入时求值的索引——外部插件想挂新格式只能改
    本文件，那就不是「可插拔」了。这里把它变成可叠加的：静态表仍是默认栈，
    插件包在 import 时调 `register_format` 叠加自己的。

    同名格式直接替换（那是「改档位」的一条路径）；扩展名冲突仍报错——
    两个格式抢一个扩展名是配置事故，不应该静默后一个赢。
    """
    existing = FORMAT_BY_ID.get(spec.format_id)
    if existing is not None and existing is not spec:
        FORMAT_BY_ID[spec.format_id] = spec
        _rebuild_extension_index(ignore=spec.format_id)
        return
    FORMAT_BY_ID[spec.format_id] = spec
    _rebuild_extension_index()


def register_tier(format_id: str, tier: Tier, *, index: int | None = None) -> None:
    """往某个格式的降级链里插一档（外部插件包用）。

    `index=None` 追加到末尾（最底一档）；否则插到指定位置（0 = 首档）。
    `FormatSpec` 是 frozen 的，所以这里是**替换整个规格对象**而不是原地改。
    格式未注册时抛 KeyError——往不存在的格式上挂档位不能静默成功。
    """
    spec = FORMAT_BY_ID.get(format_id)
    if spec is None:
        raise KeyError(f"未注册的格式 {format_id!r}")
    tiers = list(spec.tiers)
    if index is None:
        tiers.append(tier)
    else:
        tiers.insert(max(0, index), tier)
    FORMAT_BY_ID[format_id] = _replace(spec, tiers=tuple(tiers))


def apply_engine_overrides() -> None:
    """重读 `PUMICE_PDF_ENGINES` 并刷新 PDF 首档（`load_modules` 调）。

    静态表在 import 时就冻结了，环境变量可能在 import 之后才设（服务启动
    脚本、容器 env、测试夹具都会）——这里补一次重读。没设就不动，避免把
    测试里 monkeypatch 过的格式表冲掉。
    """
    raw = os.environ.get(ENV_PDF_ENGINES, "").strip()
    if not raw:
        return
    spec = FORMAT_BY_ID.get("pdf")
    if spec is None or not spec.tiers:
        return
    FORMAT_BY_ID["pdf"] = _replace(spec, tiers=(_pdf_tier(), *spec.tiers[1:]))


def _rebuild_extension_index(ignore: str | None = None) -> None:
    """重建扩展名索引。`ignore` 那个格式的扩展名不参与冲突判定（替换自身时）。"""
    index: dict[str, str] = {}
    for spec in FORMAT_BY_ID.values():
        for extension in spec.extensions:
            owner = index.get(extension)
            if owner is not None and owner != spec.format_id:
                if ignore in (owner, spec.format_id):
                    continue
                raise ValueError(
                    f"扩展名 {extension!r} 被 {owner!r} 与 {spec.format_id!r} 同时声明"
                )
            index[extension] = spec.format_id
    FORMAT_BY_EXTENSION.clear()
    FORMAT_BY_EXTENSION.update(index)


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
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return _ole2_kind(data)
    for spec in FORMATS:
        if spec.magic and _magic_ok(spec.magic, data):
            return spec.format_id
    if _verify_mhtml(data):
        return "mhtml"
    return None
