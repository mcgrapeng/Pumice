"""UI 操作台的后端通道（`/ui/api/*`）。

**为什么独立于 `/v1/*`**：`/v1/*` 是 ADR-007「认证必填」与 ADR-011 契约
冻结的正式面，是程序化调用方（RAG 管线、CLI、MCP）的接口。把 UI 会话接到
那个面上，等于让「拿到浏览器 cookie」就能免 Key 调正式 API——放松了
ADR-007，也让契约基线被迫变化。

所以 UI 走自己的前缀：契约面**零变化**，开放性变成显式可控的一件事
（`auth.json` 的 `ui.enabled`），出问题时能整块关掉而不碰正式 API。

**会话模型**：服务端签发 HttpOnly cookie，绑定**一个**租户。凭证不进 JS，
跨租户行为照旧（跨租户读一律 404，见 ADR-007 决策 4）。

**这条面比 `/v1/*` 松在哪、为什么可接受**：

- 少了 API Key/Bearer 两种机器凭证的区分——操作员不是程序。
- 少了幂等键、租户自选、多租户隔离——会话绑定单租户，天然隔离。
- 多了 ``retainSource`` 默认开启——界面要画「原文 ↔ 解析块」的对照，没
  原文就没得画（ADR-012 决策 3 的默认是「不留存」，这里只对 UI 通道放开，
  正式 API 的默认不变）。

**没放松的**：文件大小上限、格式白名单、配额、租户隔离、错误体形状——
全部复用正式面的同一套实现。
"""

from __future__ import annotations

import dataclasses
import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.sse import EventSourceResponse

from pumice.api_models import JobList, JobResponse, JobSummary
from pumice.auth import Identity
from pumice.errors import ApiError
from pumice.queue import STATUS_CANCELED, STATUS_FAILED, STATUS_SUCCEEDED, Task
from pumice.service.shared import (
    accepted,
    await_terminal,
    event_stream,
    iso,
    job_body,
    json_response,
    last_event_id,
    owned_task,
    safe_name,
    source_media_type,
    task_error,
)
from pumice.service.uploads import read_upload
from pumice.storage import render_key, result_key, source_key
from pumice.ui_session import COOKIE_NAME, UiSession

logger = logging.getLogger("pumice.ui")

router = APIRouter(prefix="/ui/api", include_in_schema=False)


def _runtime(request: Request) -> Any:
    from pumice.service.app import _runtime as runtime_of

    return runtime_of(request)


def _session(runtime: Any) -> UiSession:
    """取 UI 会话。没配会话就说明 UI 被显式关掉了——一律 403。"""
    session = runtime.ui_session
    if session is None:
        raise ApiError(403, "ui_disabled", "UI 操作台已关闭")
    return session


def _identity(request: Request, runtime: Any) -> Identity:
    """认 UI 通道的身份。

    两条路都认：

    - **会话 cookie**——操作员走这条。浏览器自动带，不用管。
    - **API Key / Bearer**——程序化调用方走这条。与正式 API 同一套凭证
      解析，所以行为一致，不会出现「同一个 Key 在一个面能用、另一个面
      不能用」的怪事。

    会话优先于 Key？反过来：**Key 优先**。带了 Key 就按 Key 认租户——
    显式凭证不该被隐式的会话覆盖。
    """
    session = _session(runtime)

    # 显式凭证优先：带了 API Key / Bearer 就按它认租户。隐式的会话不该
    # 覆盖显式凭证（凭证混淆的经典问题）。
    if request.headers.get("X-Pumice-Api-Key") or request.headers.get("Authorization"):
        try:
            return runtime.auth.authenticate(
                request.headers.get("X-Pumice-Api-Key"),
                request.headers.get("Authorization"),
            )
        except ApiError:
            raise ApiError(401, "ui_session_required", "UI 会话无效或已过期") from None

    token = request.cookies.get(COOKIE_NAME)
    tenant_id = session.verify(token)
    if not tenant_id:
        raise ApiError(401, "ui_session_required", "UI 会话无效或已过期")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        _check_origin(request)
    return Identity(tenant_id=tenant_id, principal="ui-session", kind="ui")


def _check_origin(request: Request) -> None:
    """非安全方法校验同源。

    ``SameSite=Strict`` 已经挡住跨站请求带 cookie，这一道挡住「同站不同源」
    （另一个子域上的恶意页面）。没有 ``Origin`` 头时放行——非浏览器客户端
    （curl、脚本）不带它，它们也不带 cookie，本来就进不来。
    """
    origin = request.headers.get("origin")
    if not origin:
        return
    if origin.rstrip("/") != str(request.base_url).rstrip("/"):
        raise ApiError(403, "cross_origin_denied", "跨源请求被拒绝")


async def _submit_upload(
    request: Request,
    runtime: Any,
    identity: Identity,
) -> Response:
    """收文件并提交解析。

    UI 通道默认 ``retainSource=true``——界面要把原文与解析块叠在一起
    对照，没存原文就画不出来。正式 API 的默认仍是「不留存」。
    """
    upload = await read_upload(request, runtime.settings)
    if not upload.retain_source:
        upload = dataclasses.replace(upload, retain_source=True)
    task = _submit_task(runtime, identity, upload, request)
    if not task.terminal:
        waited = await await_terminal(
            runtime, task.task_id, runtime.settings.sync_wait_s
        )
        if waited is None:
            return accepted(task, location=f"/ui/api/jobs/{task.task_id}")
        task = waited
    if task.status == STATUS_FAILED:
        raise task_error(task)
    if task.status == STATUS_CANCELED:
        raise ApiError(409, "job_canceled", "任务已取消")
    return json_response(JobResponse.model_validate(job_body(task)).model_dump(mode="json"))


def _submit_task(runtime: Any, identity: Identity, upload: Any, request: Request) -> Task:
    """提交到队列。

    走正式面同一套 `_submit`，只换 ``endpoint``——那个字段只用于幂等键
    的作用域（队列层 ``(tenant, endpoint, key)``），UI 通道没有幂等键，
    所以换掉它不影响存储路径与隔离（那些按租户与任务 ID 派生）。
    """
    from pumice.service.app import _submit

    return _submit(
        runtime,
        identity,
        upload,
        endpoint="/ui/api/jobs",
        request_id=request.state.request_id,
        idempotency_key=None,
    )


@router.post("/jobs")
async def create_job(request: Request) -> Response:
    """上传文件并解析。

    同步等结果；等待窗内没做完就转异步（202 + jobId），前端转去订阅进度。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    return await _submit_upload(request, runtime, identity)


@router.get("/jobs")
async def list_jobs(
    request: Request, cursor: str | None = None, limit: int = 20
) -> JobList:
    """列出本会话租户名下的任务。

    这是 UI 的「历史」——操作员上传完就能回来找，不用手抄任务 ID。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    tasks, next_cursor = runtime.queue.list_tasks(identity.tenant_id, cursor, limit)
    return JobList(
        items=[
            JobSummary(
                jobId=task.task_id,
                status=task.status,
                createdAt=iso(task.created_at),
                finishedAt=iso(task.finished_at) if task.finished_at else None,
            )
            for task in tasks
        ],
        nextCursor=next_cursor,
    )


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request) -> JobResponse:
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)
    return JobResponse.model_validate(job_body(task))


@router.get("/jobs/{job_id}/timings")
async def get_timings(job_id: str, request: Request) -> dict[str, object]:
    """耗时与降级遥测——与 `/v1/jobs/{id}/timings` 同形（两处同构）。"""
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)
    return {
        "jobId": task.task_id,
        "status": task.status,
        "progress": task.progress
        or {
            "stages": [],
            "pages": [],
            "tiers": [],
            "metrics": {},
            "fallback": True,
        },
    }


@router.get("/jobs/{job_id}/result")
async def get_result(job_id: str, request: Request) -> JobResponse:
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)
    if task.status != STATUS_SUCCEEDED:
        raise ApiError(409, "result_not_ready", "任务尚未成功完成")
    body = job_body(task)
    if task.result_ref:
        key = result_key(task.tenant_id, task.task_id)
        try:
            payload = runtime.store.get(key)
        except (FileNotFoundError, KeyError):
            raise ApiError(410, "result_expired", "结果已过保留期并被回收") from None
        body["result"] = json.loads(payload)
    return JobResponse.model_validate(body)


@router.get("/jobs/{job_id}/source")
async def get_source(job_id: str, request: Request) -> Response:
    """取回原始文档——界面用它渲染 PDF 并叠加解析块坐标。"""
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)
    if not task.retain_source:
        raise ApiError(404, "source_not_retained", "该任务未保留原始文档")
    key = source_key(task.tenant_id, task.task_id)
    try:
        payload = runtime.store.get(key)
    except (FileNotFoundError, KeyError):
        raise ApiError(410, "source_expired", "原始文档已过保留期并被回收") from None
    return Response(
        content=payload,
        media_type=source_media_type(task.format),
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name(task.file_name)}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/jobs/{job_id}/render")
async def get_render_view(job_id: str, request: Request) -> Response:
    """Office 文档的渲染视图（PDF）。"""
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)
    if not task.retain_source:
        raise ApiError(404, "render_not_retained", "该任务未保留原始文档")
    key = render_key(task.tenant_id, task.task_id)
    try:
        payload = runtime.store.get(key)
    except (FileNotFoundError, KeyError):
        raise ApiError(410, "render_unavailable", "该任务的渲染视图不可用") from None
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name(task.file_name)}.pdf"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/jobs/{job_id}/events", response_class=EventSourceResponse)
async def get_events(
    job_id: str,
    request: Request,
    task: Annotated[Task, Depends(_owned_ui_job)],
) -> Any:
    """订阅进度（SSE）。"""
    runtime = _runtime(request)
    async for event in event_stream(runtime, task, last_event_id(request)):
        yield event


def _owned_ui_job(job_id: str, request: Request) -> Task:
    """SSE 用的依赖：会话认证 + 租户归属检查。

    做成依赖而不是在 handler 里调：SSE handler 是 async generator，函数体
    到首次迭代才执行，那时 HTTP 状态码已经发出——抛错没法再改。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    return owned_task(runtime, identity, job_id)


__all__ = ["router"]
