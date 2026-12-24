"""对外契约模型（ADR-011）。

同步与异步两条路径返回**同一份**形状：同步端点是异步路径的薄封装，客户端
解析结果的代码两条路复用。Core Schema 由 ADR-003 冻结，不在这里改动。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from pumice.schema import ParsedFile

JobState = Literal["notStarted", "running", "succeeded", "failed", "canceled"]


class ErrorInfo(BaseModel):
    """结构化错误体（ADR-011 C10/C11）。"""

    code: str
    message: str
    requestId: str


class ResultRef(BaseModel):
    """超内联阈值的结果引用（ADR-012）。`location` 是 API 路径，不暴露存储端点。"""

    location: str
    bytes: int
    expiresAt: str


class JobResponse(BaseModel):
    """任务状态。轮询期间恒 200，业务成败只看 body（ADR-011 C3/C5）。"""

    jobId: str
    status: JobState
    requestId: str
    createdAt: str
    finishedAt: str | None = None
    result: ParsedFile | ResultRef | None = None
    error: ErrorInfo | None = None
    warnings: list[str] = Field(default_factory=list)
    #: 进度/耗时快照（可选）。不进 ``result``——耗时写进 ParsedFile 会破坏
    #: NFR-OFF-3 的可复现性口径（research/15）。无数据时不出现，不伪造 0。
    progress: JobProgress | None = None


class JobSummary(BaseModel):
    jobId: str
    status: JobState
    createdAt: str
    finishedAt: str | None = None


class JobProgress(BaseModel):
    """进度/耗时快照。全部字段可选：缺数据的调用方看 ``fallback``，不猜 0。"""

    stages: list[dict[str, Any]] = Field(default_factory=list)
    pages: list[dict[str, Any]] = Field(default_factory=list)
    tiers: list[dict[str, Any]] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    #: 快照是否来自近似值（旧任务 / 中断后补齐）——为 true 时不得当作精确耗时。
    fallback: bool = False


class JobTimings(BaseModel):
    """``GET /v1/jobs/{jobId}/timings`` 的响应。"""

    jobId: str
    status: JobState
    progress: JobProgress


class JobEvent(BaseModel):
    """SSE 进度事件（`GET /v1/jobs/{jobId}/events`）。

    与轮询端点**共用同一份状态字段**（ADR-011 的单一 schema 原则）——
    客户端切到 SSE 或轮询时,解析结果的代码不用改。

    `seq` 是单调递增的序号,用作 SSE 的 `id:`——浏览器断线重连会带上
    `Last-Event-ID`,服务端据此跳过已推过的事件。
    """

    seq: int
    status: JobState
    jobId: str
    requestId: str
    createdAt: str
    finishedAt: str | None = None
    warnings: list[str] = Field(default_factory=list)
    error: ErrorInfo | None = None
    result: ParsedFile | ResultRef | None = None


class JobList(BaseModel):
    """列表接口用 cursor 分页（ADR-012 决策 5）。"""

    items: list[JobSummary]
    nextCursor: str | None = None


class JsonParseRequest(BaseModel):
    """`application/json` 入口的程序化调用形态。

    base64 让请求体膨胀约 33%，因此它面向程序化调用；大文件的直传形态是
    multipart。URL 引用输入未实现——那会引入 SSRF 面，且预签名 URL 的生命周期
    归 ADR-012 的待决项。
    """

    plugin: str | None = None
    fileName: str = "upload"
    contentBase64: str
    retainSource: bool = False
    options: dict[str, Any] = Field(default_factory=dict)
    """解析选项，按插件解释。取值都是字符串或布尔——引擎自己判语义。"""


class ErrorResponse(BaseModel):
    """错误响应体。接入层所有错误都包成这一份形状（C10/C11）。"""

    error: ErrorInfo


class HealthResponse(BaseModel):
    status: str
    version: str
    queueDepth: int
