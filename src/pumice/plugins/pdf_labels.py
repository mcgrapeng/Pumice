"""PDF 文档级元数据：页标签（M2）与 `/Info` + XMP（M3）。

## M2 页标签 `/PageLabels`

`page_label` 此前恒为 `str(page_number + 1)`，丢掉了文档自带的标签。前言用
罗马数字（`i` `ii` `iii`）、附录用 `A-1` 这类文档很常见——消费方按标签引用
页码时全部对不上。

`pypdf` 的 `reader.page_labels` 给出**全文档**标签列表（0 基下标对齐页号）。
实测行为：

- 无 `/PageLabels` → `['1', '2', ...]`（等价于现状，不改口径）
- `/S /r` → 小写罗马 `i`；`/S /R` → 大写 `IV`；`/D` + `/St` + `/P` → `1-1`
- 畸形 `/Nums`（缺 dict）→ 回落数字标签，**不抛异常**

## M3 `/Info` 与 XMP

落 `extra.engine__pdf_info`，**不进核心 schema**——报告里 205 字段的覆辙说明
文档属性是开放集合，塞进 `ParsedFile` 会让契约跟着每个 PDF 工具的字段表漂。

`/Info` 的 8 个标准字段走 `reader.metadata`；XMP 的 5 个走 `reader.xmp_metadata`。

### 为什么 XMP 与 `/Info` 并存

PDF 有两套元数据：PDF 1.0 起的 `/Info` 字典，与 PDF 1.6+ 的 XMP 包（XAP）。
**同名字段在两套里可以不一致**——Acrobat 改标题只写 XMP，旧工具只读 `/Info`。
这里两套都读、**不合并**：消费方要「以哪套为准」是产品决定，解析层不该替它
选。`/Info` 是 PDF 原生口径，XMP 是文档管理工具口径。

### XMP 的取值形状

`pypdf` 的 `XmpInformation` 暴露的属性形状不齐，别按 `/Info` 的标量习惯读：

- `dc_title` / `dc_description` / `dc_rights` → `{语言: 文本}` 字典（`x-default` 是默认语言）
- `dc_creator` / `dc_subject` / `dc_contributor` → 列表
- `xmp_create_date` / `xmp_modify_date` → `datetime`，**时区已被 pypdf 折算过**，
  原始串不可得

这里统一规整成 `str`，多值用 `;` 连接——`/Info` 侧本来就是字符串，两套口径
不齐会让消费方写分支。
"""

from __future__ import annotations

import logging
from io import BytesIO
from typing import Any

logger = logging.getLogger("pumice.pdf_labels")

#: `/Info` 的 8 个标准字段（PDF 32000-1 §14.3.2）。键名去掉前导斜杠。
INFO_FIELDS = (
    "Title",
    "Author",
    "Subject",
    "Keywords",
    "Creator",
    "Producer",
    "CreationDate",
    "ModDate",
)

#: XMP 的 5 个字段（`pypdf` 暴露的 `XmpInformation` 属性名）。
XMP_FIELDS = (
    "dc_title",
    "dc_creator",
    "dc_description",
    "pdf_keywords",
    "xmp_create_date",
)


def page_labels(data: bytes) -> dict[int, str]:
    """返回 `{0 基页号: 标签}`。读不到返回空 dict——调用方回落 `str(page + 1)`。

    **不抛异常**：页标签是增量能力，结构坏的 PDF 也要能出正文。
    """
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data), strict=False)
        labels = reader.page_labels
    except Exception as exc:  # noqa: BLE001 - 标签是增量能力，失败不阻断主路径
        logger.info("pdf_labels.read_failed", extra={"reason": type(exc).__name__})
        return {}
    if not isinstance(labels, list):
        return {}
    return {index: str(label) for index, label in enumerate(labels) if label}


def label_for(labels: dict[int, str], page_number: int) -> str:
    """取某页的标签，没有则回落 `str(page_number + 1)`（既有口径）。"""
    return labels.get(page_number) or str(page_number + 1)


def _scalar(value: Any) -> str | None:
    """把 pypdf 的各种形状规整成字符串。

    `dc_title` 是 `{'x-default': '文本'}`、`dc_creator` 是 `['甲']`、
    `xmp_create_date` 是 `datetime`——统一成字符串，两套元数据口径一致。
    空值返回 `None`（不写进 extra，免得消费方分辨不出「没这个字段」与「空字符串」）。
    """
    if value is None:
        return None
    if isinstance(value, dict):
        # 语言字典：优先 x-default（默认语言），否则取第一个非空值
        text = value.get("x-default")
        if text is None:
            for candidate in value.values():
                if candidate:
                    text = candidate
                    break
        return _scalar(text)
    if isinstance(value, (list, tuple)):
        parts = [_scalar(item) for item in value]
        joined = "; ".join(part for part in parts if part)
        return joined or None
    text = str(value).strip()
    return text or None


def document_info(data: bytes) -> dict[str, dict[str, str]]:
    """返回 `{"info": {...}, "xmp": {...}}`，读不到的整段省略。

    两套元数据**不合并**：同名字段可以不一致，「以哪套为准」是消费方的产品
    决定，解析层不该替它选。
    """
    result: dict[str, dict[str, str]] = {}
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data), strict=False)
    except Exception as exc:  # noqa: BLE001 - 元数据是增量能力，失败不阻断主路径
        logger.info("pdf_labels.info_failed", extra={"reason": type(exc).__name__})
        return result

    try:
        metadata = reader.metadata
    except Exception:  # noqa: BLE001 - 损坏的 /Info 字典不该拖垮正文
        metadata = None
    if metadata:
        info: dict[str, str] = {}
        for field in INFO_FIELDS:
            try:
                value = _scalar(metadata.get(f"/{field}"))
            except Exception:  # noqa: BLE001 - 单个字段读不到就跳过
                continue
            if value is not None:
                info[field] = value
        if info:
            result["info"] = info

    try:
        xmp = reader.xmp_metadata
    except Exception:  # noqa: BLE001 - 畸形的 XMP 包不该拖垮正文
        xmp = None
    if xmp is not None:
        fields: dict[str, str] = {}
        for name in XMP_FIELDS:
            try:
                value = _scalar(getattr(xmp, name, None))
            except Exception:  # noqa: BLE001 - 单个字段读不到就跳过
                continue
            if value is not None:
                fields[name] = value
        if fields:
            result["xmp"] = fields

    return result
