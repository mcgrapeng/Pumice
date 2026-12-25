"""正式 API 面与 UI 面共用的内部实现。

**为什么要抽出来**：`app.py`（`/v1/*`）与 `ui_api.py`（`/ui/api/*`）要用
同一套「提交任务 → 等结果 → 取结果 / 原文 / 进度流」逻辑，但前者要 import
后者、后者要 import 前者的内部函数——直接互相 import 会成环。

所以把共用的那部分放这里，两边都从这里取。`app.py` 保留路由与契约声明，
`ui_api.py` 保留 UI 专属的会话认证。

**这个模块不是公开契约**：全是 `_` 前缀的内部函数，不进 OpenAPI，也不许
外部直接调。
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from fastapi.sse import ServerSentEvent

from pumice.api_models import JobResponse
from pumice.auth import Identity
from pumice.errors import ApiError
from pumice.queue import (
    STATUS_CANCELED,
    STATUS_FAILED,
    STATUS_SUCCEEDED,
    Task,
)
from pumice.service.uploads import Upload

RETRY_AFTER_S = "1"

# SSE 的轮询间隔比轮询端点粗：SSE 连接数可能远多于轮询客户端，0.2s 的
# 延迟上限对「看进度」足够，也避免每个连接都高频打 DB。
SSE_POLL_INTERVAL_S = 0.2
POLL_INTERVAL_S = 0.05

_STATUS_BY_CODE = {
    "encrypted": 422,
    "corrupt": 422,
    "unsupported": 415,
    "empty": 422,
    "timeout": 504,
    "spawn_failed": 500,
    "plugin_error": 500,
    "too_large": 413,
    "memory_limit": 503,
    "internal": 500,
}

_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def safe_name(raw: str | None) -> str:
    """把用户给的文件名压成安全形式。

    拼进 ``Content-Disposition`` 之前必须过一遍——原始文件名可能带引号或
    换行，能把响应头拆开。
    """
    return _UNSAFE_NAME.sub("_", raw or "")[:120] or "file"


def iso(timestamp: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def job_body(task: Task) -> dict[str, object]:
    """任务的统一响应体。正式 API 与 UI 通道用同一个形状。"""
    result: object = None
    if task.status == STATUS_SUCCEEDED:
        if task.result_inline:
            result = json.loads(task.result_inline)
        elif task.result_ref:
            result = task.result_ref
    error: object = None
    if task.status == STATUS_FAILED:
        error = {
            "code": task.error_code or "internal",
            "message": task.error_message or "",
            "requestId": task.request_id,
        }
    body: dict[str, object] = {
        "jobId": task.task_id,
        "status": task.status,
        "requestId": task.request_id,
        "createdAt": iso(task.created_at),
        "finishedAt": iso(task.finished_at) if task.finished_at else None,
        "result": result,
        "error": error,
        "warnings": task.warnings,
    }
    # 进度/耗时快照只在有数据时出现：没有数据的旧任务不能伪造 0（research/15）。
    if task.progress:
        body["progress"] = task.progress
    return body


def accepted(task: Task, *, location: str) -> JSONResponse:
    """202：还没做完。``Operation-Location`` 指向结果地址。"""
    return JSONResponse(
        status_code=202,
        content=job_body(task),
        headers={
            "Operation-Location": location,
            "Retry-After": RETRY_AFTER_S,
        },
    )


def task_error(task: Task) -> ApiError:
    """把失败任务翻译成结构化错误。"""
    code = task.error_code or "internal"
    return ApiError(
        _STATUS_BY_CODE.get(code, 500),
        code,
        task.error_message or "解析失败",
    )


async def await_terminal(runtime: Any, task_id: str, timeout_s: float) -> Task | None:
    """等任务进终态；超时返回 None（交回 202，让调用方轮询）。"""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        task = runtime.queue.get(task_id)
        if task is None:
            return None
        if task.terminal:
            return task
        if asyncio.get_running_loop().time() >= deadline:
            return None
        await asyncio.sleep(POLL_INTERVAL_S)


def owned_task(runtime: Any, identity: Identity, job_id: str) -> Task:
    """取回当前租户名下的任务。跨租户一律 404（不泄漏存在性，ADR-007 决策 4）。"""
    task = runtime.queue.get(job_id)
    if task is None or task.tenant_id != identity.tenant_id:
        raise ApiError(404, "job_not_found", "任务不存在")
    return task


def source_media_type(format_id: str) -> str:
    """按格式给 MIME。查不到就退到二进制流——不让前端因 MIME 猜错而解析失败。"""
    from pumice.plugins.formats import FORMAT_BY_ID

    spec = FORMAT_BY_ID.get(format_id)
    if spec and spec.mime_types:
        return spec.mime_types[0]
    return "application/octet-stream"


async def event_stream(
    runtime: Any, task: Task, last_event_id: int
) -> AsyncIterator[ServerSentEvent]:
    """轮询 DB，状态变化时推事件；任务进终态就收流。

    轮询而非订阅通知：DB 是权威状态源（ADR-006），轮询的间隔是可预期的
    延迟上限，且不引入 broker 这类新依赖。
    """
    seen_seq = 0
    while True:
        current = runtime.queue.get(task.task_id)
        if current is None:
            seq = task.current_event_seq
            if seq > last_event_id:
                yield ServerSentEvent(
                    data={"seq": seq, "status": STATUS_CANCELED},
                    event="progress",
                    id=str(seq),
                )
            return
        # 事件 id 用任务级事件序号（Task.current_event_seq）而不是连接内的本地
        # 计数器：同一个任务的多次订阅（多个客户端、或断线重连）必须给出相同
        # 的 id，否则 Last-Event-ID 的续传语义不成立。它同时是「有没有新东西」
        # 的判据——逐页/阶段事件会让它递增，单看 status 变化会漏掉这些事件。
        seq = current.current_event_seq
        if seq > seen_seq:
            seen_seq = seq
            if seq > last_event_id:
                body = job_body(current)
                data = {
                    "seq": seq,
                    "status": body["status"],
                    "jobId": body["jobId"],
                    "requestId": body["requestId"],
                    "createdAt": body["createdAt"],
                    "finishedAt": body.get("finishedAt"),
                    "warnings": body.get("warnings", []),
                    "error": body.get("error"),
                    "result": body.get("result"),
                }
                # 进度快照（逐页/阶段/档位）随事件一起下发——前端靠它画
                # 「解析过程」。不是新增事件名而是同一事件体的可选字段：
                # 老客户端（只读 status/seq）不受影响，单一 schema 原则不变。
                if body.get("progress") is not None:
                    data["progress"] = body["progress"]
                yield ServerSentEvent(data=data, event="progress", id=str(seq))
        if current.terminal:
            return
        await asyncio.sleep(SSE_POLL_INTERVAL_S)


def last_event_id(request: Request) -> int:
    """读断线重连带来的 ``Last-Event-ID``。解析不出就当 0（从头推）。"""
    raw = request.headers.get("last-event-id") or ""
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def read_retained_source(runtime: Any, task: Task) -> bytes:
    """取回任务的原文：先看对象存储，再回退到任务工作目录。

    **两个位置都得看**：`retainSource` 的原文不是提交时写的——worker 要等
    解析完、在翻 `succeeded` 之前才落对象存储（worker.py `_cleanup`）。
    所以一个**还在跑的任务**（或被取消的、被中断的）在对象存储里根本没
    有它，但任务目录里还放着原件。只看对象存储的话，重解析一个未完成的
    任务会拿到 410 `source_expired`——「原文已过保留期并被回收」——那是个
    假结论，原文就在磁盘上。

    两者都没有才是真的没了：410 `source_expired`。
    """
    from pathlib import Path

    from pumice.storage import source_key

    key = source_key(task.tenant_id, task.task_id)
    try:
        return runtime.store.get(key)
    except (FileNotFoundError, KeyError):
        pass
    path = Path(task.input_path)
    try:
        return path.read_bytes()
    except OSError:
        raise ApiError(
            410, "source_expired", "原始文档已过保留期并被回收，无法重解析"
        ) from None


def json_response(payload: Any) -> Response:
    """统一 JSON 响应。

    Starlette 的 ``JSONResponse`` 用 ``json.dumps(..., ensure_ascii=False)``
    内部编码，中文原样输出——不用自己包一层。
    """
    return JSONResponse(content=payload)


__all__ = [
    "Upload",
    "JobResponse",
    "accepted",
    "await_terminal",
    "event_stream",
    "iso",
    "job_body",
    "json_response",
    "last_event_id",
    "owned_task",
    "read_retained_source",
    "safe_name",
    "source_media_type",
    "task_error",
]
