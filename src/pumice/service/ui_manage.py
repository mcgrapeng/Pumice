"""UI 操作台的管理面端点：引擎清单、取消、批量、血缘、导出、统计。

**为什么单开一个模块**：`ui_api.py` 已经是 500+ 行且承载「解析回路的读端点」。
文件/任务的管理动作（取消、批量删除、批量重解析、血缘、导出、统计、引擎
清单）是另一件事——它们不参与解析回路，只读写任务表与对象存储。

**全部挂在 `/ui/api/*` 下**（ADR-015）：`/v1/*` 是 ADR-011 冻结的契约面，
这里一个字段都不动。新增这些端点对 `config/openapi-baseline.json` 零影响。

**为什么这批端点值得存在**：

- 没有「取消」→ 运行中的任务删不掉（`DELETE` 要求终态，返回 409
  `job_running`），操作员在界面上死锁。
- 没有「引擎清单」→ UI 看不到有哪些引擎、哪个会被用、哪个被拒了为什么。
- 没有「筛选/倒序」→ 首屏拿到的其实是最早的 50 条，刚上传的文件看不见。
- 没有「批量删除/批量重解析」→ 多选之后只能一个一个点。
- 没有「血缘」→ 重解析产物只能看 `parentJobId` 一个指针，看不到整棵树。
- 没有「导出」→ 拿到 JSON 之后得自己拼 Markdown。
- 没有「统计」→ 页头的「共 N 个 / 失败 N / 进行中 N」得前端自己数。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from pumice.errors import ApiError
from pumice.queue import STATUS_SUCCEEDED, Task
from pumice.service.shared import (
    iso,
    json_response,
    owned_task,
    read_retained_source,
    safe_name,
)
from pumice.service.ui_api import (
    _identity,
    _purge_objects,
    _runtime,
    _submit_task,
    _summary,
)
from pumice.service.uploads import build_upload

logger = logging.getLogger("pumice.ui.manage")

router = APIRouter(prefix="/ui/api", include_in_schema=False)

#: 批量操作一次最多收多少个任务 id。与批量上传同口径（50）——同样是为了
#: 不让一个请求把队列/数据库一次打满。
_BATCH_JOBS_LIMIT = 50


class BatchIds(BaseModel):
    """批量操作的请求体：一串任务 id。"""

    jobIds: list[str] = Field(default_factory=list)


class BatchDeleteResult(BaseModel):
    """批量删除的逐条结果。逐条成败而不是整体 4xx（与批量上传同一风格）。"""

    deleted: list[str] = Field(default_factory=list)
    skipped: list[dict[str, str]] = Field(default_factory=list)


class BatchReparseResult(BaseModel):
    jobIds: list[str] = Field(default_factory=list)
    rejected: list[dict[str, str]] = Field(default_factory=list)


class LineageNode(BaseModel):
    jobId: str
    status: str
    fileName: str
    createdAt: str
    depth: int


class LineageTree(BaseModel):
    root: LineageNode
    """整棵树（含根），从根往下按父子顺序铺开。"""
    nodes: list[LineageNode] = Field(default_factory=list)


# --- 引擎清单 -------------------------------------------------------------


@router.get("/engines")
async def list_engines(request: Request) -> dict[str, object]:
    """引擎清单：哪些格式、有哪些引擎、哪个会被用、被拒的为什么。

    与 `/v1/ready` 同一份实现（`registry.describe_engines()`）——两处口径
    曾经跑偏过：探针只看「有没有可用引擎」不看转换器档，`doc` 在没装
    soffice 的机器上探针报 ready、上传却被 415 拒。这里不重复实现。

    探针在**一次性子进程**里跑（ADR-001：服务进程不加载引擎代码）。
    结果缓存 30 秒——文件库页头与设置页会反复问它，每次起一个 Python
    子进程代价太大。
    """
    runtime = _runtime(request)
    _identity(request, runtime)
    from pumice.service.app import _probe_engines

    return _cached_probe(_probe_engines)


_PROBE_TTL_S = 30.0
_probe_cache: dict[str, object] = {}


def _cached_probe(probe: Any) -> dict[str, object]:
    import time

    now = time.monotonic()
    cached = _probe_cache.get("payload")
    stamp = _probe_cache.get("at")
    if isinstance(cached, dict) and isinstance(stamp, float) and now - stamp < _PROBE_TTL_S:
        return cached
    payload = probe()
    _probe_cache["payload"] = payload
    _probe_cache["at"] = now
    return payload


# --- 任务统计 -------------------------------------------------------------


@router.get("/stats")
async def job_stats(request: Request) -> dict[str, object]:
    """本租户的任务统计：逐状态计数、逐格式计数、总字节数。

    文件库页头的「共 N 个 / 失败 N / 进行中 N」吃这个，不是前端自己数
    当前页——那样翻页就变了。

    路径不带 `/jobs/` 前缀：`/jobs/{job_id}` 先注册，`/jobs/stats` 会被它
    当成 jobId="stats" 吃掉（实测 404 `job_not_found`）。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    return runtime.queue.count_tasks(identity.tenant_id)


# --- 取消 -----------------------------------------------------------------


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request) -> Response:
    """取消一个排队中或运行中的任务。

    **这是当前最该补的洞**：UI 通道此前完全没有 cancel，而 `DELETE` 只接受
    终态任务（运行中的返回 409 `job_running`，「请先取消再删除」）——界面
    上取消不了也删不掉，死锁。

    取消后任务落 `canceled` 终态（队列层的 `cancel` 只动 notStarted /
    running，已终态的任务返回 False → 这里报 409）。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)
    if task.terminal:
        raise ApiError(409, "job_already_terminal", "任务已结束，无法取消")
    if not runtime.queue.cancel(task.task_id):
        raise ApiError(409, "cancel_failed", "任务取消失败，请重试")
    return json_response(
        {"jobId": task.task_id, "status": "canceled", "canceled": True}
    )


# --- 批量删除 -------------------------------------------------------------


@router.post("/jobs/batch-delete")
async def batch_delete(body: BatchIds, request: Request) -> Response:
    """批量删除。逐条成败——一个运行中的任务不该让其余 49 个删不掉。

    每条都走与单条删除同一套规则：非终态跳过（带自己的 code），终态删
    任务行 + 对象存储（结果 / 原文 / 渲染视图）。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    ids = _normalize_ids(body.jobIds)
    deleted: list[str] = []
    skipped: list[dict[str, str]] = []
    for job_id in ids:
        try:
            task = owned_task(runtime, identity, job_id)
        except ApiError as exc:
            skipped.append({"jobId": job_id, "code": exc.code, "message": exc.message})
            continue
        if not task.terminal:
            skipped.append(
                {
                    "jobId": job_id,
                    "code": "job_running",
                    "message": "任务还在进行中，请先取消再删除",
                }
            )
            continue
        _purge_objects(runtime, task)
        if not runtime.queue.delete(task.task_id):
            skipped.append(
                {"jobId": job_id, "code": "delete_failed", "message": "删除失败"}
            )
            continue
        deleted.append(task.task_id)
    return json_response({"deleted": deleted, "skipped": skipped})


# --- 批量重解析 -----------------------------------------------------------


@router.post("/jobs/batch-reparse")
async def batch_reparse(body: BatchIds, request: Request) -> Response:
    """批量重解析。可以指定引擎（`?plugin=`）——「换个引擎整批再解一遍」。

    逐条成败；没有保留原文的跳过（`source_not_retained`），原文已过保留期
    的跳过（`source_expired`）。新任务带 `parentJobId` 指回原任务，原任务
    的结果不动。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    plugin = (request.query_params.get("plugin") or "").strip() or None
    ids = _normalize_ids(body.jobIds)
    created: list[str] = []
    rejected: list[dict[str, str]] = []
    for job_id in ids:
        try:
            task = owned_task(runtime, identity, job_id)
            new_task = _reparse(runtime, identity, task, request, plugin)
        except ApiError as exc:
            rejected.append({"jobId": job_id, "code": exc.code, "message": exc.message})
            continue
        created.append(new_task.task_id)
    return json_response({"jobIds": created, "rejected": rejected})


def _reparse(
    runtime: Any,
    identity: Any,
    task: Task,
    request: Request,
    plugin: str | None,
) -> Task:
    """用原任务的原文再提交一次解析。`plugin` 给定时换引擎。"""
    if not task.retain_source:
        raise ApiError(403, "source_not_retained", "该任务未保留原始文档，无法重解析")
    data = read_retained_source(runtime, task)
    upload = build_upload(
        task.file_name,
        data,
        plugin=plugin if plugin is not None else task.plugin,
        retain_source=True,
        options=task.options,
    )
    new_task = _submit_task(runtime, identity, upload, request)
    try:
        runtime.queue.set_parent(new_task.task_id, task.task_id)
    except Exception:  # noqa: BLE001 — 血缘是元信息，不阻断
        logger.warning("ui.reparse.parent_link_failed", extra={"child": new_task.task_id})
    return new_task


def _normalize_ids(raw: list[str]) -> list[str]:
    """去重、去空、限流。超限直接 413 而不是默默截断。"""
    seen: set[str] = set()
    ordered: list[str] = []
    for item in raw:
        value = str(item).strip()
        if value and value not in seen:
            seen.add(value)
            ordered.append(value)
    if len(ordered) > _BATCH_JOBS_LIMIT:
        raise ApiError(
            413,
            "too_many_jobs",
            f"一次最多批量操作 {_BATCH_JOBS_LIMIT} 个任务",
        )
    return ordered


# --- 血缘 -----------------------------------------------------------------


@router.get("/jobs/{job_id}/lineage")
async def job_lineage(job_id: str, request: Request) -> Response:
    """重解析血缘树：从根往下整棵（root + 所有后代）。

    只有单向的 `parent_job_id` 时，操作员只能看「我爹是谁」——想看「这个
    文件被重解析过几次、每次结果如何」就得自己顺着点。这里一次给全。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)

    # 先走到根：一路顺着 parent_job_id 往上，遇到缺失/跨租户就停。
    root = task
    guard = 0
    while root.parent_job_id and guard < 64:
        parent = runtime.queue.get(root.parent_job_id)
        if parent is None or parent.tenant_id != identity.tenant_id:
            break
        root = parent
        guard += 1

    nodes: list[dict[str, object]] = []
    frontier: list[tuple[Task, int]] = [(root, 0)]
    visited: set[str] = set()
    while frontier:
        current, depth = frontier.pop(0)
        if current.task_id in visited:
            continue
        visited.add(current.task_id)
        nodes.append(
            {
                "jobId": current.task_id,
                "status": current.status,
                "fileName": current.file_name,
                "createdAt": iso(current.created_at),
                "depth": depth,
            }
        )
        for child in _children(runtime, identity, current.task_id):
            frontier.append((child, depth + 1))
    root_node = nodes[0]
    return json_response({"root": root_node, "nodes": nodes})


def _children(runtime: Any, identity: Any, parent_id: str) -> list[Task]:
    """找一个任务的所有直接子任务。

    队列面没有「按 parent 查」的原生方法——从租户任务里筛。任务量在 UI
    场景是百级，一次拉 200 条足够；真到万级再给 queue 加 `list_children`。
    """
    tasks, _ = runtime.queue.list_tasks(identity.tenant_id, None, 200, order="asc")
    return [t for t in tasks if t.parent_job_id == parent_id]


# --- 导出 -----------------------------------------------------------------


@router.get("/jobs/{job_id}/export")
async def export_result(
    job_id: str, request: Request, format: str = "md", download: int = 0
) -> Response:
    """导出结果：markdown / json / html。

    `format=md` 由 `content[]` 派生（TextBlock 按 `heading_level` 出标题，
    TableBlock 出原样 HTML，`content_origin` 为页眉页脚的段落标注出来）。
    **纯派生态**——不动 `ParsedFile` schema，也就是不改变已冻结的输出契约。

    `download=1` 时带 `Content-Disposition` 让浏览器直接存盘。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    task = owned_task(runtime, identity, job_id)
    if task.status != STATUS_SUCCEEDED:
        raise ApiError(409, "result_not_ready", "任务尚未成功完成")

    payload = _result_json(runtime, task)
    kind = format.lower()
    if kind == "json":
        body = json.dumps(payload, ensure_ascii=False, indent=2)
        media_type = "application/json"
        suffix = "json"
    elif kind == "html":
        body = render_html(payload, task.file_name)
        media_type = "text/html; charset=utf-8"
        suffix = "html"
    elif kind == "md":
        body = render_markdown(payload, task.file_name)
        media_type = "text/markdown; charset=utf-8"
        suffix = "md"
    else:
        raise ApiError(422, "unsupported_export", f"不支持的导出格式 {format!r}")

    headers = {"X-Content-Type-Options": "nosniff"}
    if download:
        name = safe_name(task.file_name)
        headers["Content-Disposition"] = f'attachment; filename="{name}.{suffix}"'
    return Response(content=body, media_type=media_type, headers=headers)


def _result_json(runtime: Any, task: Task) -> dict[str, Any]:
    """取任务的结果 JSON（内联或对象存储）。"""
    from pumice.storage import result_key

    if task.result_inline:
        return json.loads(task.result_inline)
    if task.result_ref:
        key = result_key(task.tenant_id, task.task_id)
        try:
            return json.loads(runtime.store.get(key))
        except (FileNotFoundError, KeyError):
            raise ApiError(410, "result_expired", "结果已过保留期并被回收") from None
    raise ApiError(409, "result_not_ready", "任务没有可用结果")


#: 导出时排除的来源类型：页眉、页脚、批注不是正文。
_EXPORT_SKIP_ORIGINS = frozenset({"header", "footer", "comment"})


def render_markdown(payload: dict[str, Any], file_name: str) -> str:
    """把解析结果派生成 Markdown。

    标题按 `heading_level` 出 `#`（无 `heading_level` 的正文就是普通段落）；
    表格出原样 HTML（Markdown 管道表表达不了 rowspan/colspan，硬转会丢
    合并信息）；`content_origin` 是页眉/页脚/批注的跳过。
    """
    lines: list[str] = [f"# {file_name}", ""]
    for block in payload.get("content") or []:
        origin = block.get("content_origin") or "body"
        if origin in _EXPORT_SKIP_ORIGINS:
            continue
        kind = block.get("type")
        if kind == "table":
            html = block.get("html") or ""
            if html.strip():
                lines.append(html.strip())
                lines.append("")
            continue
        if kind == "image":
            page = block.get("page_number")
            lines.append(f"<!-- 图片块（第 {(page or 0) + 1} 页） -->")
            lines.append("")
            continue
        text = (block.get("text") or "").strip()
        if not text:
            continue
        level = block.get("heading_level")
        if isinstance(level, int) and 1 <= level <= 6:
            lines.append(f"{'#' * level} {text}")
        else:
            lines.append(text)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_html(payload: dict[str, Any], file_name: str) -> str:
    """派生 HTML。表格内嵌的原样 HTML 已经过前端同一套白名单清洗口径。"""
    from html import escape

    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        f"<title>{escape(file_name)}</title>",
        "<style>body{font:15px/1.7 -apple-system,'PingFang SC',sans-serif;"
        "max-width:860px;margin:40px auto;padding:0 20px}"
        "table{border-collapse:collapse;margin:12px 0}"
        "td,th{border:1px solid #ccc;padding:4px 8px}</style>",
        "</head><body>",
        f"<h1>{escape(file_name)}</h1>",
    ]
    for block in payload.get("content") or []:
        origin = block.get("content_origin") or "body"
        if origin in _EXPORT_SKIP_ORIGINS:
            continue
        kind = block.get("type")
        if kind == "table":
            html = sanitize_export_html(block.get("html") or "")
            if html:
                parts.append(f"<div>{html}</div>")
            continue
        if kind == "image":
            page = (block.get("page_number") or 0) + 1
            parts.append(f"<p><em>[图片块 · 第 {page} 页]</em></p>")
            continue
        text = escape((block.get("text") or "").strip())
        if not text:
            continue
        level = block.get("heading_level")
        if isinstance(level, int) and 1 <= level <= 6:
            parts.append(f"<h{level}>{text}</h{level}>")
        else:
            parts.append(f"<p>{text}</p>")
    parts.append("</body></html>")
    return "\n".join(parts)


def sanitize_export_html(html: str) -> str:
    """导出 HTML 时的清洗：只留表格标记，去掉可执行内容。

    `href` / `src` 也要过 scheme 白名单——剥掉 `<script>` 与 `on*` 属性挡不住
    `<a href="javascript:...">`（合法标签配危险属性）。用 `common.sanitize_url`
    与解析侧同一道闸，避免两处漂移。
    """
    import re

    from pumice.plugins.common import sanitize_url

    if not html:
        return ""
    out = re.sub(
        r"<(script|style|iframe|object|embed|template)[\s\S]*?</\1\s*>",
        "",
        html,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"</?(script|style|iframe|object|embed|template)\b[^>]*>",
        "",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", out, flags=re.IGNORECASE
    )

    def _gate(match: re.Match[str]) -> str:
        # group(0) 的前导空白必须保留——`re.sub` 把它算进匹配里，返回值里
        # 丢掉会把 `<a href=...>` 粘成 `<ahref=...>`。
        lead = match.group(0)[: len(match.group(0)) - len(match.group(0).lstrip())]
        attr, quote, value = match.group(1), match.group(2), match.group(3)
        safe = sanitize_url(value)
        if safe is None:
            return lead
        return f"{lead}{attr}={quote}{safe}{quote}"

    out = re.sub(
        r"\s(href|src)\s*=\s*(\"|')(.*?)\2",
        _gate,
        out,
        flags=re.IGNORECASE,
    )
    return out.strip()


# --- 列表筛选（扩展现有 GET /jobs 的参数，另挂一条不冲突的路径） -----------


@router.get("/files")
async def list_files(
    request: Request,
    cursor: str | None = None,
    limit: int = 50,
    status: str | None = None,
    format: str | None = None,
    q: str | None = None,
    order: str = "desc",
) -> dict[str, object]:
    """文件库列表：带筛选、搜索、倒序。

    与 `GET /ui/api/jobs` 的差别只在参数与返回形状（这里同时给 `stats`，
    页头不用发第二次请求）。`jobs` 那条保持原样，不动已有调用方。
    """
    runtime = _runtime(request)
    identity = _identity(request, runtime)
    tasks, next_cursor = runtime.queue.list_tasks(
        identity.tenant_id,
        cursor,
        limit,
        status=status or None,
        format_id=format or None,
        query=q or None,
        order=order,
    )
    return {
        "items": [_summary(task).model_dump(mode="json") for task in tasks],
        "nextCursor": next_cursor,
        "stats": runtime.queue.count_tasks(identity.tenant_id),
    }


__all__ = [
    "router",
    "render_html",
    "render_markdown",
    "sanitize_export_html",
]
