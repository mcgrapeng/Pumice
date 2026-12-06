"""出口断言与错误分类（NFR-AVL-7 / NFR-AVL-8）。

出口四件套：非空内容 / 乱码率上限 / 未被截断 / 耗时在预算内。任一不过即
判该次解析失败或降级——判定结果同时喂给指标，避免判定逻辑与指标口径两套
实现漂移（ADR-010 决策 4）。

错误四分类：encrypted / corrupt / unsupported / empty，不允许一律报成
"解析失败"。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pumice.errors import DOCUMENT_ERROR_CODES, ParseError
from pumice.schema import ParsedFile, TextBlock

GARBLE_MARKERS = ("(cid:",)
REPLACEMENT_CHAR = "�"

DEFAULT_TIME_BUDGET_S = 120.0

_ZIP_SUFFIXES = frozenset(
    {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub"}
)
_TEXT_SUFFIXES = frozenset({".txt", ".md", ".markdown", ".text", ".log", ".csv"})

_MAGIC_FORMATS = (
    (b"%PDF-", ".pdf"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", ".doc"),
    (b"{\\rtf", ".rtf"),
    (b"PK\x03\x04", ".zip"),
)

_ERROR_MARKERS = (
    ("encrypted", ("encrypted", "password", "decrypt", "locked", "密码", "加密")),
    ("unsupported", ("unsupported", "not supported", "不支持")),
    ("corrupt", ("corrupt", "damaged", "malformed", "broken", "invalid", "损坏")),
)


@dataclass
class QualityReport:
    violations: list[str] = field(default_factory=list)
    garble_ratio: float = 0.0
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return not self.violations


def garble_ratio(text: str) -> float:
    """`(cid:` 标记与 U+FFFD 替换字符占输出字符数的比例。"""
    if not text:
        return 0.0
    bad = text.count(REPLACEMENT_CHAR)
    for marker in GARBLE_MARKERS:
        bad += text.count(marker)
    return bad / len(text)


def check_result(
    result: ParsedFile,
    duration_s: float,
    budget_s: float = DEFAULT_TIME_BUDGET_S,
    garble_ceiling: float = 0.02,
) -> QualityReport:
    report = QualityReport()
    if not result.content:
        report.violations.append("empty_content")

    text = "".join(
        block.text for block in result.content if isinstance(block, TextBlock)
    )
    report.garble_ratio = garble_ratio(text)
    if report.garble_ratio > garble_ceiling:
        report.violations.append("garble_ratio_exceeded")

    report.truncated = result.diagnostics.truncated
    if report.truncated:
        report.violations.append("truncated")

    if duration_s > budget_s:
        report.violations.append("time_budget_exceeded")
    return report


def classify_error(exc: Exception) -> str:
    """把引擎侧异常收敛到 NFR-AVL-8 的文档四分类。

    宿主类错误（超时、起进程失败、超限）不是文档问题，保留原码。
    """
    if isinstance(exc, ParseError):
        if exc.code in DOCUMENT_ERROR_CODES:
            return exc.code
        if exc.code != "plugin_error":
            return exc.code
        message = exc.message.lower()
    else:
        message = str(exc).lower()

    for code, markers in _ERROR_MARKERS:
        if any(marker in message for marker in markers):
            return code
    return "corrupt"


def sniff_format(file_name: str, head: bytes) -> str:
    """按魔数校验上传内容，不信任扩展名与 Content-Type（NFR-SEC-3）。

    返回识别出的后缀（含点）；识别不出返回空串。
    """
    suffix = Path(file_name).suffix.lower()
    if suffix in _ZIP_SUFFIXES:
        return suffix if head.startswith(b"PK\x03\x04") else ""
    if suffix == ".pdf":
        return suffix if head.startswith(b"%PDF-") else ""
    if suffix in _TEXT_SUFFIXES:
        return suffix
    for magic, fmt in _MAGIC_FORMATS:
        if head.startswith(magic):
            return fmt
    return ""
