"""PDF 业务保真 8 类（M1）：outline、批注、AcroForm、附件、签名、JS/OpenAction、
线性化、Tagged/PDF-A。

## 为什么落 `extra` 不进核心 schema

报告的补齐方案是给 `ContentOrigin` 补 `annotation` / `form_field` /
`attachment` / `signature` 四个值。**没这么做**，理由：

- 加枚举值要动 schema（2.0.0 刚做过一次 major），而这 8 类**都是文档属性**，
  不是 RAG 的检索单元——批注与表单字段进 `content[]` 会被当成正文切 chunk。
- `content_origin` 的用途是「过滤导航区」，保真信息不进这个维度。

所以落 `extra.engine__pdf_fidelity`，消费方按需取；`content[]` 的正文口径不变。

## 8 类各自怎么读

| 类 | 读取方式 | 产出 |
|---|---|---|
| outline | `reader.outline` | 标题层级树 + 目标页 |
| markup 批注 | `page.annotations`（`/Annots`） | 每页的批注列表 |
| AcroForm | `reader.get_fields()` | 字段名 → 类型/值 |
| 嵌入附件 | `reader.attachments` | 文件名 + 字节数（**不出字节**） |
| 签名 | `/Root/Perms` + `/AcroForm/SigFlags` | 只报「有没有」，**不验签** |
| JS/OpenAction | `/Root/OpenAction` + `/Names/JavaScript` | 只报存在性与动作类型 |
| 线性化 | `/Linearized` | 布尔 |
| Tagged/PDF-A | `/Root/StructTreeRoot` + XMP `pdfaid` | 布尔 + 一致性级别 |

## 三条不做的

- **不验签**：验签要 PKCS#7 解析与证书链校验，是独立的安全功能。报「有签名」
  不等于「签名有效」，字段名 `has_signature` 就是这个意思。
- **不出附件字节**：NFR-SEC-8 不泄本地路径、也不该让解析响应带上任意嵌入载荷。
  只给文件名与字节数，附件要取回得走独立端点（与 `ImageBlock` 同一口径）。
- **不执行 JS**：只报存在性。`/OpenAction` 里的 JS 是文档打开时自动执行的，
  解析层连它的内容都不该展开。
"""

from __future__ import annotations

import logging
from io import BytesIO
from typing import Any

logger = logging.getLogger("pumice.pdf_fidelity")

#: 批注的 `/Subtype` → 可读名（PDF 32000-1 §12.5.6）。
_ANNOT_KINDS = {
    "/Text": "note",
    "/Popup": "popup",
    "/FreeText": "free_text",
    "/Highlight": "highlight",
    "/Underline": "underline",
    "/StrikeOut": "strikeout",
    "/Squiggly": "squiggly",
    "/Link": "link",
    "/Widget": "widget",
    "/FileAttachment": "file_attachment",
    "/Stamp": "stamp",
    "/Ink": "ink",
    "/Caret": "caret",
    "/Redact": "redact",
}

#: 单页批注条数上限。批注是审阅痕迹，一页几百条对 RAG 没意义。
MAX_ANNOTATIONS_PER_PAGE = 200

#: 文档级批注总数上限（跨页）。
MAX_ANNOTATIONS_TOTAL = 5_000

#: outline 节点数上限。
MAX_OUTLINE_ITEMS = 5_000

#: AcroForm 字段数上限。
MAX_FORM_FIELDS = 5_000


def _text(value: Any) -> str | None:
    """pypdf 对象 → 字符串；空返回 `None`（不写进 extra）。"""
    if value is None:
        return None
    try:
        text = str(value).strip()
    except Exception:  # noqa: BLE001 - 畸形容器的对象取不出字符串
        return None
    return text or None


def _outline(reader: Any) -> list[dict[str, Any]]:
    """书签树：扁平化成带 `level` 的列表（层级树在 JSON 里难遍历）。"""
    try:
        items = reader.outline
    except Exception:  # noqa: BLE001 - 畸形 outline 不该拖垮正文
        return []
    if not isinstance(items, list):
        return []
    flat: list[dict[str, Any]] = []

    def walk(nodes: list[Any], level: int) -> None:
        for node in nodes:
            if len(flat) >= MAX_OUTLINE_ITEMS:
                return
            if isinstance(node, list):
                walk(node, level + 1)
                continue
            title = _text(getattr(node, "title", None))
            if title is None:
                continue
            entry: dict[str, Any] = {"title": title, "level": level}
            try:
                entry["page"] = reader.get_destination_page_number(node)
            except Exception:  # noqa: BLE001 - 目标页解析失败只缺这一项
                entry["page"] = None
            flat.append(entry)

    walk(items, 0)
    return flat


def _annotations(reader: Any, pages: tuple[int, ...] | None) -> dict[str, list[dict[str, Any]]]:
    """逐页批注。`/Widget`（表单控件）与 `/Link` 也算批注——它们都在 `/Annots` 里。"""
    result: dict[str, list[dict[str, Any]]] = {}
    total = 0
    try:
        page_count = len(reader.pages)
    except Exception:  # noqa: BLE001 - 页结构读不出来就没有批注可报
        return result
    indices = pages if pages is not None else tuple(range(page_count))
    for index in indices:
        if index >= page_count or total >= MAX_ANNOTATIONS_TOTAL:
            continue
        try:
            annots = reader.pages[index].annotations
        except Exception:  # noqa: BLE001 - 单页批注读不到就跳过
            continue
        if not annots:
            continue
        entries: list[dict[str, Any]] = []
        for annot in annots:
            if total >= MAX_ANNOTATIONS_TOTAL:
                break
            if len(entries) >= MAX_ANNOTATIONS_PER_PAGE:
                break
            subtype = _text(annot.get("/Subtype"))
            entries.append(
                {
                    "kind": _ANNOT_KINDS.get(subtype or "", subtype or "unknown"),
                    "contents": _text(annot.get("/Contents")),
                    "author": _text(annot.get("/T")),
                    # 矩形是 PDF 用户空间点值（未归一化）——与 BBox 的 0..1 口径
                    # 不同，这里原样给，消费方要归一化得自己拿页面尺寸算。
                    "rect": [float(v) for v in (annot.get("/Rect") or [])]
                    if annot.get("/Rect") is not None
                    else None,
                }
            )
            total += 1
        if entries:
            result[str(index)] = entries
    return result


def _form_fields(reader: Any) -> dict[str, dict[str, Any]]:
    """AcroForm 字段：`{字段名: {type, value, flags}}`。"""
    try:
        fields = reader.get_fields()
    except Exception:  # noqa: BLE001 - 畸形 AcroForm 不该拖垮正文
        return {}
    if not fields:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for name, field in list(fields.items())[:MAX_FORM_FIELDS]:
        result[str(name)] = {
            "type": _text(field.get("/FT")),
            "value": _text(field.get("/V")),
            "flags": _text(field.get("/Ff")),
        }
    return result


def _attachments(reader: Any) -> list[dict[str, Any]]:
    """嵌入附件的清单（**只给文件名与字节数，不出字节**——NFR-SEC-8）。"""
    try:
        attachments = reader.attachments
    except Exception:  # noqa: BLE001 - 附件读不到就当没有
        return []
    if not attachments:
        return []
    result: list[dict[str, Any]] = []
    for name, payload in attachments.items():
        # pypdf 给的是 `list[bytes]`（同名多份）；取第一份的字节数。
        size = len(payload[0]) if payload else 0
        result.append({"name": str(name), "bytes": size})
    return result


def _flags(reader: Any) -> dict[str, Any]:
    """文档级布尔标志：签名、JS/OpenAction、线性化、Tagged、PDF-A。"""
    flags: dict[str, Any] = {}
    try:
        root = reader.trailer["/Root"]
    except Exception:  # noqa: BLE001 - trailer 读不到就没有标志可报
        return flags

    # 签名：/Root/Perms 存签名证书，/AcroForm/SigFlags 标记有无签名域。
    # **不验签**——报「有签名」不等于「签名有效」。
    try:
        acroform = root.get("/AcroForm") or {}
        sig_flags = acroform.get("/SigFlags") if hasattr(acroform, "get") else None
        flags["has_signature"] = bool("/Perms" in root or sig_flags)
    except Exception:  # noqa: BLE001 - 标志读取失败按 False
        flags["has_signature"] = False

    # JS：/Root/OpenAction（打开即执行）与 /Names/JavaScript（命名脚本）。
    # **只报存在性与动作类型，不展开内容**——解析层不该碰可执行载荷。
    #
    # `has_javascript` 覆盖两处：OpenAction 的 `/S` 是 `/JavaScript`，或存在命名
    # 脚本表。只看 `/Names/JavaScript` 会漏掉「打开即执行」那一类——那恰恰是
    # 最该让消费方知道的。
    try:
        action = root.get("/OpenAction")
        action_kind: str | None
        if action is None:
            action_kind = None
        elif hasattr(action, "get") and action.get("/S") is not None:
            action_kind = _text(action.get("/S"))
        else:
            # 数组形式（[page, /Fit]）不是动作，是打开时的视图位置
            action_kind = "view"
        flags["open_action"] = action_kind
        names = root.get("/Names")
        has_named_js = bool(
            names is not None
            and hasattr(names, "get")
            and names.get("/JavaScript") is not None
        )
        flags["has_javascript"] = action_kind == "/JavaScript" or has_named_js
    except Exception:  # noqa: BLE001 - 标志读取失败按缺省
        flags.setdefault("open_action", None)
        flags.setdefault("has_javascript", False)

    flags["linearized"] = "/Linearized" in root
    flags["tagged"] = "/StructTreeRoot" in root

    # PDF-A：一致性级别在 XMP 的 pdfaid 命名空间里。
    try:
        xmp = reader.xmp_metadata
    except Exception:  # noqa: BLE001 - 畸形 XMP 包按非 PDF-A
        xmp = None
    if xmp is not None:
        part = _text(getattr(xmp, "pdfaid_part", None))
        conformance = _text(getattr(xmp, "pdfaid_conformance", None))
        if part:
            flags["pdfa_part"] = part
            if conformance:
                flags["pdfa_conformance"] = conformance
    return flags


def document_fidelity(
    data: bytes, pages: tuple[int, ...] | None = None
) -> dict[str, Any]:
    """读 8 类保真信息。全程不抛异常——保真是增量能力，正文优先。

    返回的键按「有内容才写」原则省略空项，调用方直接写进 `extra`。
    """
    result: dict[str, Any] = {}
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data), strict=False)
    except Exception as exc:  # noqa: BLE001 - 结构坏的 PDF 走不到这里
        logger.info("pdf_fidelity.open_failed", extra={"reason": type(exc).__name__})
        return result

    outline = _outline(reader)
    if outline:
        result["outline"] = outline
    annotations = _annotations(reader, pages)
    if annotations:
        result["annotations"] = annotations
    fields = _form_fields(reader)
    if fields:
        result["form_fields"] = fields
    attachments = _attachments(reader)
    if attachments:
        result["attachments"] = attachments
    flags = _flags(reader)
    if flags:
        result["flags"] = flags
    return result
