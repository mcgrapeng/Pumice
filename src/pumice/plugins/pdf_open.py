"""加密 PDF 的准入：区分「需要口令」（拒收）与「仅权限加密」（放行）。

PDF 的「加密」有两种（file-parser-api 2026-12-16 的同一结论）：

- **需要打开口令**：`decrypt("")` 失败 → 必须拒收，错误码 `encrypted`（NFR-AVL-8）。
- **仅权限加密**：空密码即可打开，作者只关了复制/编辑等权限。大量 PDF 属于
  这一类——一律 422 会误杀可正常阅读的文档。

放行做法是**重写成未加密副本再交给引擎**：pdf-inspector 与 pypdf 都按
`/Encrypt` 标记拒收/误判，重写后它们看到的是一份普通 PDF。重写只降级到
内容本身，不改动任何解析口径（页序、坐标都不变）。

体积上限：重写需要把整份文档打进内存（pypdf 的 clone），超过
`MAX_PERMISSION_ENCRYPTED_BYTES` 按加密拒收——宁缺毋滥，不冒 OOM 的风险。
"""

from __future__ import annotations

import logging
from io import BytesIO

from pumice.errors import ParseError

logger = logging.getLogger("pumice.pdf_open")

#: 仅权限加密 PDF 放行的体积上限（100 MB，与 file-parser-api 的配置同量级）。
MAX_PERMISSION_ENCRYPTED_BYTES = 100 * 1024 * 1024


def _has_encrypt_marker(data: bytes) -> bool:
    """trailer 里的 `/Encrypt` 是否存在。从尾部往前扫 4 KB（PDF 允许尾部垃圾）。"""
    tail = data[-4096:] if len(data) > 4096 else data
    return b"/Encrypt" in tail


def open_pdf(data: bytes) -> tuple[bytes, bool]:
    """返回 `(可解析的 PDF 字节, 是否做过权限解密重写)`。

    未加密直接原样返回 `(data, False)`；需要口令抛 `ParseError("encrypted")`；
    仅权限加密返回重写后的字节。
    """
    if not _has_encrypt_marker(data):
        return data, False
    if len(data) > MAX_PERMISSION_ENCRYPTED_BYTES:
        # 体积太大的加密文档不尝试重写——重写要把整份文档读进内存。
        raise ParseError("encrypted", "PDF 已加密，需要口令")
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError as exc:  # pragma: no cover - 依赖缺失由准入期拦住
        raise ParseError("encrypted", "PDF 已加密，需要口令") from exc
    try:
        reader = PdfReader(BytesIO(data), strict=False)
    except Exception as exc:  # noqa: BLE001 - 结构损坏交给后续引擎报 corrupt
        logger.info("pdf_open.reader_failed", extra={"reason": type(exc).__name__})
        return data, False
    if not getattr(reader, "is_encrypted", False):
        # 尾部有 `/Encrypt` 字样但不是真加密（比如正文里出现这几个字）——
        # 原样交给引擎，不做多余重写。
        return data, False
    try:
        opened = reader.decrypt("")
    except Exception as exc:  # noqa: BLE001 - 试解抛异常一律按「需要口令」拒收
        logger.info("pdf_open.decrypt_error", extra={"reason": type(exc).__name__})
        raise ParseError("encrypted", "PDF 已加密，需要口令") from exc
    if not opened:
        raise ParseError("encrypted", "PDF 已加密，需要口令")
    try:
        writer = PdfWriter(clone_from=reader)
        sink = BytesIO()
        writer.write(sink)
    except Exception as exc:  # noqa: BLE001 - 重写失败按加密拒收（宁可误拒）
        logger.info("pdf_open.rewrite_failed", extra={"reason": type(exc).__name__})
        raise ParseError("encrypted", "PDF 已加密，需要口令") from exc
    return sink.getvalue(), True
