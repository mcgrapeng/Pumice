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

from pumice.api_models import JobResponse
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
    read_retained_source,
    safe_name,
    source_media_type,
    task_error,
)
from pumice.service.ui_models import UiBatchResult, UiJobList, UiJobSummary
from pumice.service.uploads import build_upload, form_options, read_upload
from pumice.storage import render_key, result_key, source_key
from pumice.ui_session import COOKIE_NAME, UiSession

logger = logging.getLogger("pumice.ui")

router = APIRouter(prefix="/ui/api", include_in_schema=False)

#: 一次批量提交最多收多少个文件。批量是给「一整个文件夹」用的，不是无限量——
#: 无上限时一个恶意请求能把队列一次塞满（ADR-006 的队列深度是另一道闸，
#: 但这里先把明显过量的请求挡在读 body 之前）。
_BATCH_FILES_LIMIT = 50

#: multipart 的边界与头部开销余量（同 uploads.py 的口径）。
_MULTIPART_OVERHEAD = 1 << 20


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


@router.post("/jobs/batch")
async def create_jobs_batch(request: Request) -> Response:
    """批量上传并解析。

    **一个文件失败不影响其余**。批量里混进一个加密文件、一个不支持的
    格式、一个超出体积上限的文件是常态——让整批 422 等于让操作员一个
    个试。所以逐文件处理：能进队列的进队列，不能的进 ``rejected`` 并带上
    自己的错误码。

    请求体是 ``multipart/form-data``，字段名 ``file`` **可重复**（浏览器
    的 ``<input type=file multiple>`` 直接对得上）。

    同步还是异步？**异步**。批量等同步没有意义——等 120 秒后只回来一串
    jobId，不如立刻返回、让前端自己去订阅每个任务的进度。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)

    declared = request.headers.get("content-length")
    if (
        declared
        and declared.isdigit()
        and int(declared)
        > runtime.settings.max_upload_bytes * _BATCH_FILES_LIMIT + _MULTIPART_OVERHEAD
    ):
        raise ApiError(
            413,
            "too_large",
            f"批量上传内容超过 {runtime.settings.max_upload_bytes * _BATCH_FILES_LIMIT} 字节上限",
        )

    form = await request.form()
    files = form.getlist("file")
    if not files:
        raise ApiError(422, "missing_file", "multipart 请求缺少 file 字段")
    if len(files) > _BATCH_FILES_LIMIT:
        raise ApiError(
            413,
            "too_many_files",
            f"一次最多批量提交 {_BATCH_FILES_LIMIT} 个文件",
        )

    # 引擎/选项对整批生效（表单只能送字符串）：`plugin` 锁定单引擎，
    # `options[k]=v` 传解析选项。单文件上传走 read_upload 本来就认这两个，
    # 批量不认的话「批量上传指定引擎」就是一条走不通的路。
    plugin_hint = str(form.get("plugin") or "").strip() or None
    options = form_options(form)

    job_ids: list[str] = []
    rejected: list[dict[str, str]] = []
    for item in files:
        name = getattr(item, "filename", "") or "upload"
        try:
            upload = await _upload_from_file(
                item,
                name,
                runtime.settings,
                retain_source=True,
                plugin=plugin_hint,
                options=options,
            )
            task = _submit_task(runtime, identity, upload, request)
            job_ids.append(task.task_id)
        except ApiError as exc:
            rejected.append(
                {"fileName": name, "code": exc.code, "message": exc.message}
            )

    return json_response(
        UiBatchResult(jobIds=job_ids, rejected=rejected).model_dump(mode="json")
    )


@router.post("/jobs/{job_id}/reparse")
async def reparse_job(job_id: str, request: Request) -> Response:
    """用同一个原文重新解析一次。

    **重解析产出的是新任务，不是覆盖原任务。** 原任务的结果保持不变——
    排障时「当时解析成什么样」和「现在换个引擎再解一遍」要能并排看。
    新任务带 ``parentJobId`` 指回原任务，血缘关系在任务台上能看出来。

    前提：原任务必须保留了原文。没保留就没什么可重解析——原文已经不在
    了，只能重新上传（403 `source_not_retained`）。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)
    if not task.retain_source:
        raise ApiError(403, "source_not_retained", "该任务未保留原始文档，无法重解析")

    data = read_retained_source(runtime, task)
    # `?plugin=` 换引擎再解一遍（可选）。不传就沿用原任务的引擎锁定。
    plugin = (request.query_params.get("plugin") or "").strip() or task.plugin

    # 走正式面的格式识别与引擎选择（同一套校验），不走捷径——
    # 重解析得到的结果要和重新上传同一个文件完全一致。
    upload = build_upload(
        task.file_name,
        data,
        plugin=plugin,
        retain_source=True,
        options=task.options,
    )
    new_task = _submit_task(runtime, identity, upload, request)
    # 血缘：父子关系在任务台里显示。
    _set_parent(runtime, new_task.task_id, task.task_id)
    return json_response(
        JobResponse.model_validate(job_body(new_task)).model_dump(mode="json")
    )


def _set_parent(runtime: Any, child_id: str, parent_id: str) -> None:
    """记下重解析血缘。写失败不影响任务本身（任务已经入队了）。"""
    try:
        runtime.queue.set_parent(child_id, parent_id)
    except Exception:  # noqa: BLE001 — 血缘是元信息，不阻断
        logger.warning("ui.reparse.parent_link_failed", extra={"child": child_id})


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, request: Request) -> Response:
    """删除任务。

    删三样东西：任务行、结果对象、原文与渲染视图。留下结果对象是泄漏——
    客户最敏感的就是原文。

    **运行中的任务不能直接删**（409 `job_running`）：worker 手里的租约会
    悬着，lease 到期后它会被重新领走，却已经找不到任务行，落不了结果。
    要删就先 cancel（它会落成 canceled 终态），再删。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)

    if not task.terminal:
        raise ApiError(409, "job_running", "任务还在进行中，请先取消再删除")

    _purge_objects(runtime, task)
    deleted = runtime.queue.delete(task.task_id)
    if not deleted:
        raise ApiError(409, "delete_failed", "任务删除失败，请重试")

    return json_response({"jobId": task.task_id, "deleted": True})


def _purge_objects(runtime: Any, task: Task) -> None:
    """删掉任务关联的对象存储内容。

    逐个删、逐个吞异常——某个对象不在了（已过保留期）不该让整个删除失败。
    """
    keys = [
        result_key(task.tenant_id, task.task_id),
        source_key(task.tenant_id, task.task_id),
        render_key(task.tenant_id, task.task_id),
    ]
    for key in keys:
        try:
            runtime.store.delete(key)
        except Exception:  # noqa: BLE001 — 尽力清理，不阻断删除
            logger.warning(
                "ui.delete.object_failed",
                extra={"task_id": task.task_id, "key": key},
            )


async def _upload_from_file(
    item: Any,
    name: str,
    settings: Any,
    *,
    retain_source: bool,
    plugin: str | None = None,
    options: dict[str, Any] | None = None,
) -> Any:
    """把一个 multipart 文件条目变成 `Upload`。

    体积上限、格式识别、插件可用性全部走 `uploads.py` 的同一套实现——
    批量提交不能有一套比单文件宽松的校验（那会变成绕过限流的口子）。
    """
    size = getattr(item, "size", None)
    if size is not None and size > settings.max_upload_bytes:
        raise ApiError(
            413, "too_large", f"上传内容超过 {settings.max_upload_bytes} 字节上限"
        )
    data = await item.read()
    if len(data) > settings.max_upload_bytes:
        raise ApiError(
            413, "too_large", f"上传内容超过 {settings.max_upload_bytes} 字节上限"
        )
    return build_upload(
        name,
        data,
        plugin=plugin,
        retain_source=retain_source,
        options=options,
    )


@router.get("/jobs")
async def list_jobs(
    request: Request, cursor: str | None = None, limit: int = 20
) -> UiJobList:
    """列出本会话租户名下的任务。

    这是 UI 的「历史」——操作员上传完就能回来找，不用手抄任务 ID。

    返回的是 **UI 自己的** summary 形状（带文件名/格式/体积），不是正式面
    的 `JobSummary`：正式面的形状在 ADR-011 的冻结契约里，只有 jobId 与
    状态——列表里全是 32 位十六进制串的话，操作员认不出哪个是自己的文件。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    tasks, next_cursor = runtime.queue.list_tasks(identity.tenant_id, cursor, limit)
    return UiJobList(
        items=[_summary(task) for task in tasks],
        nextCursor=next_cursor,
    )


def _summary(task: Task) -> UiJobSummary:
    return UiJobSummary(
        jobId=task.task_id,
        status=task.status,
        createdAt=iso(task.created_at),
        finishedAt=iso(task.finished_at) if task.finished_at else None,
        fileName=task.file_name,
        format=task.format,
        inputBytes=task.input_bytes,
        parentJobId=task.parent_job_id,
        retainSource=task.retain_source,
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
