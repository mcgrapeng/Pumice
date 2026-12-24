"""UI 操作台自己的请求/响应模型。

**为什么不在 `api_models.py` 里加**：`api_models.py` 是 ADR-011 冻结的对外
契约面，`/v1/*` 的 OpenAPI 基线（`config/openapi-baseline.json`）按它生成。
往里加字段会改契约基线——那是给客户的承诺，不是操作台的自留地。

ADR-015 已经把 UI 划在独立前缀 `/ui/api/*` 上了：这条面用会话 cookie
认证、契约可自由演进。所以 UI 的模型住在这里，与冻结面彻底分开。

`UiJobSummary` 比 `JobSummary` 多几样操作台真正需要的东西：文件名（列表里
全是 32 位十六进制 ID 的话，操作员认不出哪个是自己的文件）、格式、体积、
重解析血缘。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from pumice.api_models import JobState


class UiJobSummary(BaseModel):
    """任务台列表里的一行。"""

    jobId: str
    status: JobState
    createdAt: str
    finishedAt: str | None = None
    #: 原始文件名（展示用，服务端已压过安全字符）。
    fileName: str
    #: 识别出的格式 id（pdf / docx / xlsx ...）。
    format: str
    #: 原始文件字节数。列表排序按它比按时间更有用（大的先看）。
    inputBytes: int
    #: 重解析血缘：这一行是从哪个任务派生的。原始提交为 None。
    parentJobId: str | None = None
    #: 该任务是否保留了原文。保留才能「原文 ↔ 块」对照，也是重解析的前提。
    retainSource: bool = False


class UiJobList(BaseModel):
    """任务台列表。分页语义与正式面一致（cursor 分页，ADR-012 决策 5）。"""

    items: list[UiJobSummary]
    nextCursor: str | None = None


class UiBatchResult(BaseModel):
    """批量提交的结果。

    **不是一个整体成败，而是一份逐文件的账**：批量解析里混进一个
    加密文件或一个不支持的格式是常态，不该让整批失败。成功的进
    `jobIds`，失败的进 `rejected`（带文件自己的错误码与原因）——操作员
    看得懂「哪几个进去了、哪几个没进去、为什么」。
    """

    #: 成功提交的任务 id（已入队，解析在后台跑）。
    jobIds: list[str] = Field(default_factory=list)
    #: 逐文件的失败原因。`fileName` 是原始文件名，`code` 是结构化错误码。
    rejected: list[dict[str, str]] = Field(default_factory=list)
