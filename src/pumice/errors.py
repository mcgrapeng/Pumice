"""稳定错误码。文档自身的问题与宿主/运行环境的问题分开，便于调用方分类处理。"""

from __future__ import annotations

# NFR-AVL-8 的错误四分类：文档自身的问题
DOCUMENT_ERROR_CODES = frozenset({"encrypted", "corrupt", "unsupported", "empty"})

# 宿主与运行环境的问题
KERNEL_ERROR_CODES = frozenset(
    {"timeout", "spawn_failed", "plugin_error", "too_large", "memory_limit", "internal"}
)

ALL_ERROR_CODES = DOCUMENT_ERROR_CODES | KERNEL_ERROR_CODES

# 对外错误文案只按错误码给固定措辞。引擎的原始异常文本不进响应体也不进任务
# 表——那里面可能带内部路径或文档片段（NFR-SEC-5 / NFR-SEC-8）。原始细节只留
# 在服务端日志，调用方拿 requestId 去查。
PUBLIC_MESSAGES: dict[str, str] = {
    "encrypted": "文档已加密，无法解析",
    "corrupt": "文档已损坏，无法解析",
    "unsupported": "不支持的文件类型",
    "empty": "解析成功但内容为空",
    "timeout": "解析超时，任务已被终止",
    "spawn_failed": "无法启动解析进程",
    "plugin_error": "解析引擎内部错误",
    "too_large": "文档超出解析上限",
    "memory_limit": "解析进程超出内存上限，任务已被终止",
    "internal": "服务内部错误",
}


def public_message(code: str) -> str:
    """按错误码取固定文案。未登记的码回落到通用文案。"""
    return PUBLIC_MESSAGES.get(code, "文档解析失败")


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
