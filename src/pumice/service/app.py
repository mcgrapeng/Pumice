"""FastAPI 接入层（M1）。

同步端点是异步路径的薄封装：两条入口共用一条入队-认领-执行路径与同一份
结果 schema（ADR-006 决策 2 / ADR-011 §二）。所有响应体都带 requestId（C11）。

租户只由服务端从凭证派生；跨租户访问一律 404，不泄露任务是否存在
（ADR-007）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent

from pumice import __version__
from pumice.api_models import (
    HealthResponse,
    JobList,
    JobResponse,
    JobSummary,
    JobTimings,
)
from pumice.auth import Authenticator, Identity, load_authenticator
from pumice.config import Settings
from pumice.errors import ApiError, ParseError, public_message
from pumice.ui_session import COOKIE_NAME, UiSession, load_or_create_secret
from pumice.kernel.runner import Kernel, KernelConfig
from pumice.observability import (
    auth_denied_total,
    metrics_payload,
    span,
    task_queue_depth,
    tasks_total,
)
from pumice.queue import (
    STATUS_CANCELED,
    STATUS_FAILED,
    STATUS_NOT_STARTED,
    STATUS_SUCCEEDED,
    DbTaskQueue,
    DuplicateTask,
    Task,
)
from pumice.schema import SCHEMA_VERSION
from pumice.service.uploads import Upload, read_upload
from pumice.storage import (
    ObjectStore,
    build_store,
    render_key,
    result_key,
    source_key,
)
from pumice.ui import index_html
from pumice.worker import Worker

router = APIRouter()

logger = logging.getLogger("pumice.service")

IDEMPOTENCY_KEY = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
POLL_INTERVAL_S = 0.05
# SSE 的轮询间隔比轮询端点粗：SSE 连接数可能远多于轮询客户端，
# 0.2s 的延迟上限对「看进度」足够，也避免每个连接都高频打 DB。
SSE_POLL_INTERVAL_S = 0.2
RETRY_AFTER_S = "1"

# UI 会话在「没配 auth.json」时用的专属租户。API 端点仍要求凭证（ADR-007
# 的「未认证默认拒绝」），所以这不是放行——只是让操作台有个落点。
UI_DEFAULT_TENANT = "ui"

# OpenAPI 里逐个声明的错误状态。文档自身的问题、认证、配额与运行期故障都在内，
# 客户按 status + error.code 分支，不靠猜。
_DECLARED_ERROR_STATUSES = (
    "400",
    "401",
    "404",
    "409",
    "413",
    "415",
    "422",
    "429",
    "500",
    "503",
    "504",
)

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


@dataclass
class Runtime:
    settings: Settings
    auth: Authenticator
    queue: DbTaskQueue
    store: ObjectStore
    kernel: Kernel
    worker: Worker
    # UI 会话。无 auth.json 或 UI 被显式关掉时为 None。
    ui_session: UiSession | None = None


# --- 端点 ---------------------------------------------------------------


@router.post("/v1/parse", response_model=JobResponse)
async def parse_sync(request: Request) -> Response:
    """同步解析。等待窗内没做完就转异步，不返 504（ADR-011 §二）。"""
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    upload = await read_upload(request, runtime.settings)
    task = _submit(
        runtime,
        identity,
        upload,
        endpoint="/v1/parse",
        request_id=request.state.request_id,
        idempotency_key=_idempotency_key(request),
    )
    if not task.terminal:
        waited = await _await_terminal(runtime, task.task_id, runtime.settings.sync_wait_s)
        if waited is None:
            return _accepted(task)
        task = waited
    if task.status == STATUS_FAILED:
        raise _task_error(task)
    if task.status == STATUS_CANCELED:
        raise ApiError(409, "job_canceled", "任务已取消")
    if task.result_ref:
        # 结果超内联阈值，同步路径同样转异步（ADR-011 §二 ②）
        return _accepted(task)
    return JSONResponse(status_code=200, content=_job_body(task))


@router.post("/v1/jobs", response_model=JobResponse)
async def create_job(request: Request) -> Response:
    """异步提交。202 + Operation-Location + body jobId（C2）。"""
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    upload = await read_upload(request, runtime.settings)
    task = _submit(
        runtime,
        identity,
        upload,
        endpoint="/v1/jobs",
        request_id=request.state.request_id,
        idempotency_key=_idempotency_key(request),
    )
    return _accepted(task)


@router.get("/v1/jobs", response_model=JobList)
async def list_jobs(request: Request, cursor: str | None = None, limit: int = 20) -> JobList:
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    tasks, next_cursor = runtime.queue.list_tasks(identity.tenant_id, cursor, limit)
    return JobList(
        items=[
            JobSummary(
                jobId=task.task_id,
                status=task.status,
                createdAt=_iso(task.created_at),
                finishedAt=_iso(task.finished_at) if task.finished_at else None,
            )
            for task in tasks
        ],
        nextCursor=next_cursor,
    )


@router.get("/v1/jobs/{job_id}/timings", response_model=JobTimings)
async def get_job_timings(job_id: str, request: Request) -> JobTimings:
    """耗时与降级遥测（research/15 §3.3）。

    只读、与轮询同鉴权；未跑完也返回当前快照（轮询恒 200 原则）。无数据时
    `progress.fallback` 为 true——不能伪造 0。
    """
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    task = _owned_task(runtime, identity, job_id)
    return JobTimings.model_validate(
        {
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
    )


@router.get("/v1/jobs/{job_id}", response_model=JobResponse)
async def get_job(job_id: str, request: Request) -> JobResponse:
    """轮询。进行中也恒 200，业务成败只看 body（C3/C5）。"""
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    task = _owned_task(runtime, identity, job_id)
    return JobResponse.model_validate(_job_body(task))


@router.delete("/v1/jobs/{job_id}", response_model=JobResponse)
async def cancel_job(job_id: str, request: Request) -> JobResponse:
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    task = _owned_task(runtime, identity, job_id)
    runtime.queue.cancel(task.task_id)
    refreshed = runtime.queue.get(task.task_id) or task
    return JobResponse.model_validate(_job_body(refreshed))


@router.get("/v1/jobs/{job_id}/result", response_model=JobResponse)
async def get_result(job_id: str, request: Request) -> JobResponse:
    """取回结果。超内联阈值的结果在对象存储里，这里代理取回，不暴露存储端点。"""
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    task = _owned_task(runtime, identity, job_id)
    if task.status != STATUS_SUCCEEDED:
        raise ApiError(409, "result_not_ready", "任务尚未成功完成")
    body = _job_body(task)
    if task.result_ref:
        key = result_key(task.tenant_id, task.task_id)
        try:
            payload = runtime.store.get(key)
        except (FileNotFoundError, KeyError):
            raise ApiError(410, "result_expired", "结果已过保留期并被回收") from None
        body["result"] = json.loads(payload)
    return JobResponse.model_validate(body)


@router.get("/v1/jobs/{job_id}/source")
async def get_source(job_id: str, request: Request) -> Response:
    """取回原始文档。

    给「解析结果 ↔ 原文对照」的界面用：前端用 pdf.js 渲染原文档，把
    解析出的块 bbox（0..1 归一化）叠上去——坐标是 PDF 原生坐标，与
    归一化 bbox 精确对齐，不用服务端出图。

    原文默认不留存（ADR-012 决策 3：原始文档是客户最敏感的数据）。
    只有请求时带 `retainSource=true` 的任务才有这个端点的内容。
    """
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    task = _owned_task(runtime, identity, job_id)
    if not task.retain_source:
        raise ApiError(404, "source_not_retained", "该任务未请求保留原始文档")
    key = source_key(task.tenant_id, task.task_id)
    try:
        payload = runtime.store.get(key)
    except (FileNotFoundError, KeyError):
        raise ApiError(410, "source_expired", "原始文档已过保留期并被回收") from None
    return Response(
        content=payload,
        media_type=_source_media_type(task.format),
        headers={
            # 原文按原始文件名下载，但文件名由服务端拼装（防头注入）。
            "Content-Disposition": f'attachment; filename="{_safe_name(task.file_name)}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


def _source_media_type(format_id: str) -> str:
    """按格式给 MIME。查不到就退到二进制流——不让前端因 MIME 猜错而解析失败。"""
    from pumice.plugins.formats import FORMAT_BY_ID

    spec = FORMAT_BY_ID.get(format_id)
    if spec and spec.mime_types:
        return spec.mime_types[0]
    return "application/octet-stream"


@router.get("/v1/jobs/{job_id}/render")
async def get_render_view(job_id: str, request: Request) -> Response:
    """取回原文的渲染视图（PDF）。

    Office 文档没有固定页面——pdf.js 打不开 docx/xlsx/pptx，坐标也就
    没有对照物。服务端把原文渲染成 PDF，前端照常用 pdf.js 渲染它，
    渲染定位算出的 bbox 就与页面一一对应了。

    PDF 任务没有这个端点的内容（本身就能渲染，不需要转一遍）。
    """
    runtime = _runtime(request)
    identity = await _authenticate(request, runtime)
    task = _owned_task(runtime, identity, job_id)
    if not task.retain_source:
        raise ApiError(404, "render_not_retained", "该任务未请求保留原始文档")
    key = render_key(task.tenant_id, task.task_id)
    try:
        payload = runtime.store.get(key)
    except (FileNotFoundError, KeyError):
        raise ApiError(410, "render_unavailable", "该任务的渲染视图不可用") from None
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{_safe_name(task.file_name)}.pdf"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/v1/jobs/{job_id}/events", response_class=EventSourceResponse)
async def get_events(
    job_id: str,
    request: Request,
    task: Annotated[Task, Depends(_owned_job)],
) -> Any:
    """订阅任务进度（SSE）。

    **为什么是 SSE 而不是 WebSocket**：解析进度是纯单向语义；SSE 在 FastAPI
    0.135 有原生支持（`fastapi.sse.EventSourceResponse`），不需要新依赖，也不
    需要跨副本的 pub/sub——ADR-006 已定「任务状态的权威存储始终是 DB」，
    这里每轮从 DB 读权威状态即可。

    浏览器原生 `EventSource` 会自动重连并带上 `Last-Event-ID`，服务端据此
    跳过已推过的事件。

    **鉴权走依赖注入**：本 handler 是 async generator，函数体在首次迭代前
    不执行——在里面抛 ApiError 时 HTTP 状态码已经发出，改不了了。依赖在
    响应开始前解析，404/401 能正常返回。
    """
    runtime = _runtime(request)
    last_event_id = _last_event_id(request)
    async for event in _event_stream(runtime, task, last_event_id):
        yield event


def _last_event_id(request: Request) -> int:
    """读断线重连带来的 `Last-Event-ID`。解析不出就当 0（从头推）。"""
    raw = request.headers.get("last-event-id") or ""
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


async def _event_stream(
    runtime: Runtime, task: Task, last_event_id: int
) -> AsyncIterator[ServerSentEvent]:
    """轮询 DB，状态变化时推事件；任务进终态就收流。

    轮询而非订阅通知：DB 是权威状态源（ADR-006），轮询的间隔是可预期的
    延迟上限，且不引入 broker 这类新依赖。任务通常秒级完成，轮询间隔
    取 0.2s——比轮询端点的 0.05s 粗，避免 SSE 连接多时压 DB。
    """
    seen_seq = 0
    while True:
        current = runtime.queue.get(task.task_id)
        if current is None:
            seq = task.current_event_seq
            if seq > last_event_id:
                yield ServerSentEvent(
                    data={"seq": seq, "status": "canceled"},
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
                body = _job_body(current)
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
                # 进度快照随事件下发（与 /ui/api 侧同构）：前端靠它画解析过程。
                if body.get("progress") is not None:
                    data["progress"] = body["progress"]
                yield ServerSentEvent(data=data, event="progress", id=str(seq))
        if current.terminal:
            return
        await asyncio.sleep(SSE_POLL_INTERVAL_S)


@router.get("/v1/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    runtime = _runtime(request)
    depth = runtime.queue.depth()
    task_queue_depth.set(depth)
    return HealthResponse(status="ok", version=__version__, queueDepth=depth)


@router.get("/v1/version")
async def version() -> dict[str, str]:
    return {"version": __version__, "schemaVersion": SCHEMA_VERSION}


@router.get("/v1/ready")
async def ready(request: Request) -> dict[str, Any]:
    """部署自检：这套环境到底能解析什么。

    `/v1/health` 只回答「进程活着」——私有化交付时客户真正要确认的是
    「能解析吗」：引擎加载了吗？认证配了吗？MinerU 通不通？

    **引擎探测在子进程里做**：服务进程按 ADR-001 的隔离设计**不加载引擎
    代码**（引擎只在解析子进程里 import，崩溃不污染服务进程）。所以这里
    起一个一次性探针子进程查引擎可用性，服务进程自己不受影响。
    """
    runtime = _runtime(request)
    probe = _probe_engines()

    return {
        "version": __version__,
        "schemaVersion": SCHEMA_VERSION,
        "authConfigured": runtime.settings.auth_file is not None,
        "mineruConfigured": bool(os.environ.get("PUMICE_MINERU_URL", "").strip()),
        "airGap": os.environ.get("PUMICE_AIRGAP", "1") == "1",
        **probe,
    }


_PROBE_TIMEOUT_S = 30.0


def _probe_engines() -> dict[str, Any]:
    """在一次性子进程里查引擎可用性。

    探针走 `python -c`，与内核子进程同一套解释器与依赖环境——查出来的
    可用性与真实解析时一致。
    """
    script = (
        "import json\n"
        "from pumice.plugins.registry import load_modules, describe_engines\n"
        "load_modules()\n"
        "print(json.dumps(describe_engines()))\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT_S,
            cwd=str(Path(__file__).resolve().parents[2]),
            env={**os.environ, "PYTHONPATH": _src_root()},
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"formats": {}, "rejectedPlugins": {}, "probeError": str(exc)}
    if proc.returncode != 0:
        return {
            "formats": {},
            "rejectedPlugins": {},
            "probeError": (proc.stderr or "").strip()[-300:],
        }
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"formats": {}, "rejectedPlugins": {}, "probeError": "探针输出无法解析"}
    return payload


def _src_root() -> str:
    """源码根目录（pip 安装后没有 src/，此时用 site-packages）。"""
    candidate = Path(__file__).resolve().parents[2]
    return str(candidate) if (candidate / "pumice").is_dir() else ""


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    payload, content_type = metrics_payload()
    return Response(content=payload, headers={"Content-Type": content_type})


# --- 内部实现 -----------------------------------------------------------


def _runtime(request: Request) -> Runtime:
    return request.app.state.runtime


async def _authenticate(request: Request, runtime: Runtime) -> Identity:
    """正式 API 面的认证。

    **只认 API Key / Bearer**（ADR-007）。UI 会话**不在这里兜底**——
    否则「拿到浏览器 cookie」就能免 Key 调正式 API，认证必填这条就破了。
    UI 走自己的前缀 `/ui/api/*`，在那里用会话 cookie 认证。
    """
    try:
        return runtime.auth.authenticate(
            request.headers.get("X-Pumice-Api-Key"),
            request.headers.get("Authorization"),
        )
    except ApiError as exc:
        auth_denied_total.labels(reason=exc.code).inc()
        raise


def _idempotency_key(request: Request) -> str | None:
    raw = (request.headers.get("Idempotency-Key") or "").strip()
    if not raw:
        return None
    if not IDEMPOTENCY_KEY.match(raw):
        raise ApiError(
            400,
            "invalid_idempotency_key",
            "Idempotency-Key 必须是 1–64 位的 [a-zA-Z0-9-_]",
        )
    return raw


def _submit(
    runtime: Runtime,
    identity: Identity,
    upload: Upload,
    *,
    endpoint: str,
    request_id: str,
    idempotency_key: str | None,
) -> Task:
    settings = runtime.settings
    if runtime.queue.depth() >= settings.queue_max_depth:
        raise ApiError(429, "queue_saturated", "队列已满，请退避后重试")
    quota = runtime.auth.quota(identity.tenant_id)
    running, queued = runtime.queue.count_active(identity.tenant_id)
    if queued >= quota.max_queued_tasks or running >= quota.max_concurrent_tasks:
        raise ApiError(429, "tenant_quota_exceeded", "租户配额已用尽，请降低提交速率")

    # 格式进指纹：同样字节的 txt 与 md 不是同一个任务
    fingerprint = (
        f"{hashlib.sha256(upload.data).hexdigest()}:{upload.format}:{upload.plugin}"
    )
    if idempotency_key:
        existing = runtime.queue.find_idempotent(
            identity.tenant_id, endpoint, idempotency_key
        )
        if existing is not None:
            if existing.param_fingerprint != fingerprint:
                raise ApiError(
                    409,
                    "idempotency_conflict",
                    "同一幂等键对应的参数与既有任务不一致",
                )
            return existing

    task_id = uuid.uuid4().hex
    with span(
        "pumice.job.submit",
        **{
            "pumice.task.id": task_id,
            "pumice.format": upload.format,
            "pumice.input.bytes": len(upload.data),
            "pumice.endpoint": endpoint,
        },
    ):
        task = _persist_task(
            runtime, identity, upload, settings, task_id, endpoint, request_id, fingerprint, idempotency_key
        )
    tasks_total.labels(status="enqueued").inc()
    task_queue_depth.set(runtime.queue.depth())
    return task


def _persist_task(
    runtime: Runtime,
    identity: Identity,
    upload: Upload,
    settings: Settings,
    task_id: str,
    endpoint: str,
    request_id: str,
    fingerprint: str,
    idempotency_key: str | None,
) -> Task:
    task = Task(
        task_id=task_id,
        tenant_id=identity.tenant_id,
        request_id=request_id,
        endpoint=endpoint,
        status=STATUS_NOT_STARTED,
        plugin=upload.plugin,
        format=upload.format,
        file_name=upload.file_name,
        input_path="",
        input_bytes=len(upload.data),
        param_fingerprint=fingerprint,
        idempotency_key=idempotency_key,
        created_at=time.time(),
        retain_source=upload.retain_source,
        options=dict(upload.options),
    )
    task_dir = settings.work_dir / quote(identity.tenant_id, safe="") / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    path = task_dir / _safe_name(upload.file_name)
    path.write_bytes(upload.data)
    task.input_path = str(path)
    try:
        runtime.queue.enqueue(task)
    except DuplicateTask as dup:
        if dup.existing.param_fingerprint != fingerprint:
            raise ApiError(
                409,
                "idempotency_conflict",
                "同一幂等键对应的参数与既有任务不一致",
            ) from None
        return dup.existing
    return task


def _owned_job(job_id: str, request: Request) -> Task:
    """取回当前租户名下的任务。

    做成依赖而不是在 handler 里直接调：SSE handler 是 async generator，
    函数体到首次迭代才执行，那时 HTTP 状态码已经发出——抛错没法再改。
    依赖在响应开始前解析，404/401 能正常返回。
    """
    runtime = _runtime(request)
    try:
        identity = runtime.auth.authenticate(
            request.headers.get("X-Pumice-Api-Key"),
            request.headers.get("Authorization"),
        )
    except ApiError as exc:
        auth_denied_total.labels(reason=exc.code).inc()
        raise
    return _owned_task(runtime, identity, job_id)


def _owned_task(runtime: Runtime, identity: Identity, job_id: str) -> Task:
    task = runtime.queue.get(job_id)
    if task is None or task.tenant_id != identity.tenant_id:
        raise ApiError(404, "job_not_found", "任务不存在")
    return task


async def _await_terminal(
    runtime: Runtime, task_id: str, timeout_s: float
) -> Task | None:
    deadline = time.monotonic() + timeout_s
    while True:
        task = runtime.queue.get(task_id)
        if task is None:
            return None
        if task.terminal:
            return task
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(POLL_INTERVAL_S)


def _job_body(task: Task) -> dict[str, object]:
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
        "createdAt": _iso(task.created_at),
        "finishedAt": _iso(task.finished_at) if task.finished_at else None,
        "result": result,
        "error": error,
        "warnings": task.warnings,
    }
    # 进度/耗时快照只在有数据时出现：没有数据的旧任务不能伪造 0（research/15）。
    if task.progress:
        body["progress"] = task.progress
    return body


def _accepted(task: Task) -> JSONResponse:
    return JSONResponse(
        status_code=202,
        content=_job_body(task),
        headers={
            "Operation-Location": f"/v1/jobs/{task.task_id}",
            "Retry-After": RETRY_AFTER_S,
        },
    )


def _task_error(task: Task) -> ApiError:
    code = task.error_code or "internal"
    return ApiError(
        _STATUS_BY_CODE.get(code, 500),
        code,
        task.error_message or "解析失败",
    )


def _error_response(
    request: Request, status_code: int, code: str, message: str
) -> JSONResponse:
    """错误体形状固定：`error.code` + `error.message` + `error.requestId`（ADR-011 C10）。"""
    request_id = getattr(request.state, "request_id", "")
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {"code": code, "message": message, "requestId": request_id}
        },
    )


def _safe_name(raw: str | None) -> str:
    name = UNSAFE_NAME.sub("_", Path(raw or "upload").name)
    return name or "upload"


def _iso(timestamp: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(timestamp))


# --- 应用装配 -----------------------------------------------------------


def build_runtime(
    settings: Settings, authenticator: Authenticator | None = None
) -> Runtime:
    """装配运行期对象。HTTP 面与 MCP 面共用这一份，两边口径不会分叉。"""
    authenticator = authenticator or load_authenticator(settings.auth_file)
    queue = DbTaskQueue(settings.db_path, lease_s=settings.lease_s)
    store = build_store(
        settings.store_backend,
        settings.object_dir,
        bucket=settings.s3_bucket,
        endpoint=settings.s3_endpoint,
        region=settings.s3_region,
        access_key_id=settings.s3_access_key_id,
        secret_access_key=settings.s3_secret_access_key,
    )
    kernel = Kernel(
        KernelConfig(
            result_inline_max_bytes=settings.result_inline_max_bytes,
            # NFR-ISO-4：任务工作目录建在服务数据目录下，与上传/结果同一根，
            # 便于运维统一清理与排查。
            work_dir_base=str(settings.work_dir / "tasks"),
        )
    )
    worker = Worker(
        queue,
        kernel,
        store,
        inline_max_bytes=settings.result_inline_max_bytes,
        garble_ceiling=settings.garble_ratio_ceiling,
        concurrency=settings.worker_concurrency,
    )
    return Runtime(
        settings=settings,
        auth=authenticator,
        queue=queue,
        store=store,
        kernel=kernel,
        worker=worker,
        ui_session=_build_ui_session(settings, authenticator),
    )


def _build_ui_session(
    settings: Settings, authenticator: Authenticator
) -> UiSession | None:
    """装配 UI 会话。

    UI 是给人用的操作台——让人在浏览器里粘贴 API Key 既难用也不该。所以
    服务端给 UI 签一个**部署级会话**：绑定单一租户，凭证是 HttpOnly
    cookie，不进 JS。

    租户怎么定：
    - ``auth.json`` 的 ``ui.tenant_id`` 显式指定就用它；
    - 没说但只有**一个**租户时就用它；
    - 多个租户且没指定 → 不签发（多租户部署不该让 UI 随便落一个租户，
      要用得显式指定）。

    API 端点的契约完全不变——仍只认 API Key / Bearer。
    """
    access = authenticator.ui
    if access is not None and not access.enabled:
        return None
    if access is not None and access.tenant_id:
        tenant_id = access.tenant_id
    else:
        tenants = authenticator.known_tenants()
        if len(tenants) == 1:
            tenant_id = next(iter(tenants))
        elif len(tenants) > 1:
            logger.info("ui.session_disabled", reason="多租户部署需显式指定 ui.tenant_id")
            return None
        else:
            # 没有任何租户（未配 auth.json）：UI 用一个专属租户。
            # API 仍然要求凭证，所以这不是「未认证放行」。
            tenant_id = UI_DEFAULT_TENANT
    secret = load_or_create_secret(settings.data_dir)
    return UiSession(secret=secret, tenant_id=tenant_id)


def _mount_mcp(app: FastAPI, runtime: Runtime) -> Any | None:
    """把 streamable HTTP 的 MCP 面挂到 `/mcp`（ADR-013 §三）。

    `mcp` 是可选 extra：没装就不挂，REST 面照常服务。不接 AI 助手的部署
    不该为它付镜像体积与许可面成本。
    """
    try:
        from pumice.mcp_server import MCP_PATH, build_server
    except ImportError:
        logger.info("mcp.not_installed")
        return None
    server = build_server(runtime)
    app.mount(MCP_PATH, server.streamable_http_app())
    return server


def create_app(
    settings: Settings | None = None,
    authenticator: Authenticator | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    runtime = build_runtime(settings, authenticator)
    worker = runtime.worker

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        thread: threading.Thread | None = None
        if settings.embedded_worker:
            thread = threading.Thread(
                target=worker.run_forever, name="pumice-worker", daemon=True
            )
            thread.start()
        mcp = _mount_mcp(app, runtime)
        try:
            if mcp is None:
                yield
            else:
                async with mcp.session_manager.run():
                    yield
        finally:
            worker.stop()
            if thread is not None:
                thread.join(timeout=5)

    app = FastAPI(title="Pumice", version=__version__, lifespan=lifespan)
    app.state.runtime = runtime
    app.include_router(router)
    _mount_ui(app)
    _mount_ui_api(app)
    _mount_ui_fallback(app)
    _describe_contract(app)

    @app.exception_handler(ApiError)
    async def _on_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return _error_response(request, exc.status_code, exc.code, exc.message)

    @app.exception_handler(ParseError)
    async def _on_parse_error(request: Request, exc: ParseError) -> JSONResponse:
        # 只给稳定错误码与固定文案，原始异常文本不进响应体
        return _error_response(
            request, _STATUS_BY_CODE.get(exc.code, 500), exc.code, public_message(exc.code)
        )

    @app.exception_handler(RequestValidationError)
    async def _on_invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(request, 422, "invalid_request", "请求参数不合法")

    @app.middleware("http")
    async def _request_id(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
        return await _with_request_id(response, request.state.request_id)

    return app


def _mount_ui(app: FastAPI) -> None:
    """挂上解析可视化界面。

    两种形态自动切换：

    - **构建产物**（默认）：`frontend/` 的 React 源码编译到 `ui/dist/`，
      随 wheel 分发。客户机零 Node、离线可用——Node 只在开发机与 CI
      编译阶段存在，编译完就是纯静态文件（ADR-014）。
    - **手写单文件**（回退）：`ui/index.html`，内联 CSS/JS，pdf.js 从
      `vendor/` 加载。构建产物缺失时用它，保证「没编译也能看」。

    界面**不要求鉴权**：它只是个渲染壳，真正的数据仍走受保护的 API
    端点——前端把 API Key 放在 localStorage 里自己带。
    """
    from starlette.staticfiles import StaticFiles

    from pumice.ui import DIST_ASSETS, UI_DIR, VENDOR_DIR, has_build

    if has_build():
        app.mount("/ui/assets", StaticFiles(directory=str(DIST_ASSETS)), name="ui-assets")
    if VENDOR_DIR.is_dir():
        app.mount("/ui/vendor", StaticFiles(directory=str(VENDOR_DIR)), name="ui-vendor")

    if not (UI_DIR / "index.html").exists() and not has_build():
        return

    @app.get("/ui", include_in_schema=False)
    async def ui_index() -> Response:
        # 重定向到带尾斜杠的路径——页面里的相对引用以目录为基准，
        # `/ui`（无尾斜杠）会把 `vendor/` 解析到站点根目录去。
        return RedirectResponse(url="/ui/", status_code=307)

    @app.get("/ui/", include_in_schema=False)
    async def ui_index_slash(request: Request) -> Response:
        response = Response(content=index_html(), media_type="text/html; charset=utf-8")
        return _attach_ui_session(request, response)



def _mount_ui_fallback(app: FastAPI) -> None:
    """操作台的前端路由回退（SPA fallback）。

    **必须在 `/ui/api/*` 之后注册**：FastAPI 按注册顺序匹配，catch-all
    挂在前面会把 API 全吃掉。

    操作台现在是多页应用（`/ui/files`、`/ui/jobs/<id>` 等），在深链接上
    直接刷新、或把 URL 发给同事时，服务端必须把 index.html 送过去让前端
    路由接手——否则刷新就 404。

    只接管**非资源**路径：`/ui/assets`、`/ui/vendor` 和 `/ui/api` 已经有
    自己的路由，走到这里说明文件真的不存在——那就是 404。
    """
    from pumice.ui import UI_DIR, has_build

    if not has_build() and not (UI_DIR / "index.html").exists():
        return

    @app.get("/ui/{path:path}", include_in_schema=False)
    async def ui_spa_fallback(path: str, request: Request) -> Response:
        if path.startswith(("api/", "assets/", "vendor/")) or path == "api":
            raise HTTPException(status_code=404, detail="Not Found")
        response = Response(content=index_html(), media_type="text/html; charset=utf-8")
        return _attach_ui_session(request, response)


def _mount_ui_api(app: FastAPI) -> None:
    """挂上 UI 操作台的后端通道（`/ui/api/*`）。

    独立于 `/v1/*`：那是 ADR-007「认证必填」与 ADR-011 契约冻结的正式面，
    UI 会话不能进那个面（否则拿到 cookie 就能免 Key 调正式 API）。
    这个前缀不进 OpenAPI——它是操作台的自留地，不是客户契约的一部分。
    """
    from pumice.service.ui_api import router as ui_router
    from pumice.service.ui_manage import router as ui_manage_router

    app.include_router(ui_router)
    # 管理面（引擎清单 / 取消 / 批量 / 血缘 / 导出 / 统计 / 文件库列表）。
    # 与 `ui_api.py` 同一个前缀、同一套会话认证，只是分文件放。
    app.include_router(ui_manage_router)


def _attach_ui_session(request: Request, response: Response) -> Response:
    """给 UI 页面挂上会话 cookie。

    浏览器拿到的是 HttpOnly cookie——JS 读不到，页面里的 XSS 也拿不到。
    ``SameSite=Strict`` 让跨站请求不带它，CSRF 因此失活。

    已有有效会话就不重发（否则每次刷新都换 token）。
    """
    runtime = _runtime(request)
    session = runtime.ui_session
    if session is None:
        return response
    if session.verify(request.cookies.get(COOKIE_NAME)):
        return response
    # ``secure`` 跟着请求协议走：客户内网常常是 HTTP（没有 TLS 终结），
    # 写死 True 会让浏览器直接拒收 cookie，界面就登不上去了。走 HTTPS
    # 的部署仍然拿到 Secure 标记。
    secure = request.url.scheme == "https"
    response.set_cookie(
        COOKIE_NAME,
        session.mint(),
        httponly=True,
        samesite="strict",
        secure=secure,
        path="/",
        max_age=session.ttl_s,
    )
    return response


def _describe_contract(app: FastAPI) -> None:
    """把 ADR-011 裁的契约面写进 OpenAPI。

    认证方案、幂等键、202 的 `Operation-Location`/`Retry-After` 与错误体形状都在
    这里声明，冻结基线才能比对这些字段——不写进 schema 的契约等于没有契约。
    """
    app.openapi = lambda: _contract_schema(app)  # type: ignore[method-assign]


def _contract_schema(app: FastAPI) -> dict[str, Any]:
    if app.openapi_schema is None:
        schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
        schema["components"].setdefault("securitySchemes", {}).update(
            {
                "ApiKey": {"type": "apiKey", "in": "header", "name": "X-Pumice-Api-Key"},
                "Bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"},
            }
        )
        schema["security"] = [{"ApiKey": []}, {"Bearer": []}]
        # ErrorInfo 已在 components 里登记，pydantic 自带的 $defs 会重复一份
        schema["components"]["schemas"]["ErrorResponse"] = {
            "title": "ErrorResponse",
            "type": "object",
            "required": ["error"],
            "properties": {"error": {"$ref": "#/components/schemas/ErrorInfo"}},
        }
        _declare_responses(schema)
        app.openapi_schema = schema
    return app.openapi_schema


def _declare_responses(schema: dict[str, Any]) -> None:
    """给每个端点补上统一错误体；提交端点另补 202 头与幂等键。"""
    error = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}}}
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            if method not in ("get", "post", "delete"):
                continue
            for status in _DECLARED_ERROR_STATUSES:
                operation["responses"].setdefault(status, error)
            if method == "post" and path in ("/v1/parse", "/v1/jobs"):
                operation["responses"].setdefault(
                    "202",
                    {
                        "description": "任务尚未终态，须按 Operation-Location 轮询",
                        "headers": {
                            "Operation-Location": {"schema": {"type": "string"}},
                            "Retry-After": {"schema": {"type": "string"}},
                        },
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/JobResponse"}}
                        },
                    },
                )
                operation.setdefault("parameters", []).append(
                    {
                        "name": "Idempotency-Key",
                        "in": "header",
                        "required": False,
                        "schema": {"type": "string", "pattern": IDEMPOTENCY_KEY.pattern},
                    }
                )


async def _with_request_id(response: Response, request_id: str) -> Response:
    """给每个 JSON 响应体补上 requestId（C11）。已带的不覆盖。"""
    media = response.headers.get("content-type", "").split(";")[0].strip()
    if media != "application/json":
        return response
    body = b"".join([chunk async for chunk in response.body_iterator])
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    headers = {
        key: value
        for key, value in response.headers.items()
        if key.lower() not in ("content-length", "content-type")
    }
    if isinstance(payload, dict):
        payload.setdefault("requestId", request_id)
        return JSONResponse(status_code=response.status_code, content=payload, headers=headers)
    return Response(
        content=body,
        status_code=response.status_code,
        headers=headers,
        media_type="application/json",
    )


app = create_app()
