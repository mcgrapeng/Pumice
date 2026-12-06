"""稳定错误码。文档自身的问题与宿主/运行环境的问题分开，便于调用方分类处理。"""

from __future__ import annotations

# NFR-AVL-8 的错误四分类：文档自身的问题
DOCUMENT_ERROR_CODES = frozenset({"encrypted", "corrupt", "unsupported", "empty"})

# 宿主与运行环境的问题
KERNEL_ERROR_CODES = frozenset(
    {"timeout", "spawn_failed", "plugin_error", "too_large", "internal"}
)

ALL_ERROR_CODES = DOCUMENT_ERROR_CODES | KERNEL_ERROR_CODES


class ParseError(Exception):
    """带稳定错误码的失败。错误码是对外契约的一部分，不随措辞变化。"""

    def __init__(self, code: str, message: str) -> None:
        if code not in ALL_ERROR_CODES:
            raise ValueError(f"未知错误码 {code!r}")
        super().__init__(message)
        self.code = code
        self.message = message


class ApiError(Exception):
    """接入层错误：带 HTTP 状态码与稳定错误码。

    认证、鉴权、限流、幂等冲突走这里；文档与内核问题走 `ParseError`。
    """

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
