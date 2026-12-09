"""MCP server（NFR-API-2 / ADR-013）。

工具集与 REST 端点同构，不多不少——MCP 不是绕过 ADR-007 的后门。
凭证从进程环境读（`PUMICE_API_KEY` / `PUMICE_TOKEN`，与 CLI 同源）；
streamable HTTP 传输下另接受 REST 同源请求头。凭证永不出现在返回体、
日志或异常文本里。

两种传输：
- stdio：`pumice-mcp`，本机 AI 客户端直接起进程
- streamable HTTP：挂在服务进程的 `/mcp`，与 `/v1/*` 同端口同 uvicorn
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from pumice import __version__
from pumice.errors import ApiError
from pumice.schema import SCHEMA_VERSION

MCP_PATH = "/mcp"
# 默认只等 30 秒：AI 助手的会话不该被一份长文档阻塞住，超时返回未终态任务
DEFAULT_WAIT_S = 30.0
INSTRUCTIONS = (
    "Pumice 文档解析。parse_document 提交并等到终态返回完整结果；"
    "大文档或批处理用 submit_document + get_job + get_result 分步走。"
)

# 工具名 → REST 端点。测试据此断言两边不漂移（ADR-013 §一）。
TOOL_ENDPOINTS = {
    "parse_document": "POST /v1/parse",
    "submit_document": "POST /v1/jobs",
    "get_job": "GET /v1/jobs/{job_id}",
    "get_result": "GET /v1/jobs/{job_id}/result",
    "cancel_job": "DELETE /v1/jobs/{job_id}",
    "list_jobs": "GET /v1/jobs",
    "health": "GET /v1/health",
}


def _error(code: str, message: str) -> ToolError:
    """工具失败。`code` 是稳定字符串，与 REST 的 `error.code` 同源。

    密钥与文档内容都不进 `message`（ADR-007）。
    """
    return ToolError(json.dumps({"error": {"code": code, "message": message}}, ensure_ascii=False))


async def _identity(runtime: Any, ctx: Context | None) -> Any:
    """凭证优先级：请求头（streamable HTTP）> 进程环境（stdio）。

    租户只由服务端从凭证派生，客户端自报的一律忽略（ADR-007）。
    """
    api_key = os.environ.get("PUMICE_API_KEY") or None
    token = os.environ.get("PUMICE_TOKEN") or None
    headers = getattr(_http_request(ctx), "headers", None)
    if headers is not None:
        api_key = headers.get("X-Pumice-Api-Key") or api_key
        authorization = headers.get("Authorization")
        if authorization:
            token = authorization
    try:
        return runtime.auth.authenticate(api_key, token)
    except ApiError as exc:
        raise _error(exc.code, exc.message) from None


def _http_request(ctx: Context | None) -> Any | None:
    """streamable HTTP 下是 starlette `Request`；stdio 下没有请求上下文。"""
    if ctx is None:
        return None
    try:
        return ctx.request_context.request
    except ValueError:
        return None


def _body(task: Any) -> dict[str, Any]:
    return {
        "jobId": task.task_id,
        "status": task.status,
        "requestId": task.request_id,
        "createdAt": task.created_at,
        "finishedAt": task.finished_at,
        "result": task.result_inline and json.loads(task.result_inline),
        "error": (
            {"code": task.error_code, "message": task.error_message}
            if task.status == "failed"
            else None
        ),
        "warnings": list(task.warnings),
    }


def _decode(file_name: str, content_base64: str) -> tuple[str, bytes]:
    try:
        data = base64.b64decode(content_base64, validate=True)
    except (ValueError, TypeError):
        raise _error("invalid_request", "content_base64 不是合法的 base64") from None
    return file_name or "upload", data


async def _submit(
    runtime: Any,
    identity: Any,
    file_name: str,
    content_base64: str,
    plugin: str | None,
    ctx: Context | None,
) -> Any:
    """入队。直接复用接入层的 `_submit`，配额、幂等、格式识别口径只有一份。"""
    from pumice.service.app import _submit as enqueue
    from pumice.service.uploads import _build

    name, data = _decode(file_name, content_base64)
    if len(data) > runtime.settings.max_upload_bytes:
        raise _error("too_large", f"上传内容超过 {runtime.settings.max_upload_bytes} 字节上限")
    try:
        upload = await asyncio.to_thread(_build, name, data, plugin or None)
    except ApiError as exc:
        raise _error(exc.code, exc.message) from None
    try:
        return await asyncio.to_thread(
            enqueue,
            runtime,
            identity,
            upload,
            endpoint="/v1/jobs",
            request_id=_request_id(ctx),
            idempotency_key=None,
        )
    except ApiError as exc:
        raise _error(exc.code, exc.message) from None


def _request_id(ctx: Context | None) -> str:
    if ctx is None:
        return ""
    try:
        return str(ctx.request_context.request_id or "")
    except ValueError:
        return ""


async def _await_terminal(runtime: Any, task_id: str, timeout_s: float) -> Any | None:
    import time

    deadline = time.monotonic() + timeout_s
    while True:
        task = await asyncio.to_thread(runtime.queue.get, task_id)
        if task is None or task.terminal:
            return task
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(0.05)


def build_server(runtime: Any) -> FastMCP:
    """按给定的 `Runtime` 装出 MCP server。`runtime` 由调用方装配。"""
    server = FastMCP(
        name="pumice",
        instructions=INSTRUCTIONS,
        stateless_http=True,
        # 子应用自身挂在 `/`，由宿主 mount 到 `MCP_PATH`。设成 `MCP_PATH` 会与
        # 挂载前缀拼成 `/mcp/mcp`，实际不可达。
        streamable_http_path="/",
    )

    @server.tool()
    async def parse_document(
        file_name: str,
        content_base64: str,
        plugin: str | None = None,
        wait_s: float = DEFAULT_WAIT_S,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """提交文档并等到终态，返回完整解析结果。

        file_name 只用来定格式，真正的格式结论由内容给出。
        等不到终态就返回未终态任务，改用 get_job 轮询——AI 助手的会话不该
        被一份长文档阻塞住。
        """
        identity = await _identity(runtime, ctx)
        task = await _submit(runtime, identity, file_name, content_base64, plugin, ctx)
        if not task.terminal:
            waited = await _await_terminal(runtime, task.task_id, wait_s)
            if waited is None:
                return _body(task)
            task = waited
        if task.status == "failed":
            raise _error(task.error_code or "internal", task.error_message or "解析失败")
        return await _with_result(runtime, identity, task)

    @server.tool()
    async def submit_document(
        file_name: str,
        content_base64: str,
        plugin: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """异步提交，立即返回未终态任务。大文档或批处理用这个。"""
        identity = await _identity(runtime, ctx)
        return _body(await _submit(runtime, identity, file_name, content_base64, plugin, ctx))

    @server.tool()
    async def get_job(job_id: str, ctx: Context | None = None) -> dict[str, Any]:
        """查任务状态。进行中也是正常返回，业务成败只看 status。"""
        identity = await _identity(runtime, ctx)
        return _body(await _owned(runtime, identity, job_id))

    @server.tool()
    async def get_result(job_id: str, ctx: Context | None = None) -> dict[str, Any]:
        """取回解析结果。超内联阈值的结果由服务端代理取回，不暴露存储端点。"""
        identity = await _identity(runtime, ctx)
        task = await _owned(runtime, identity, job_id)
        if task.status != "succeeded":
            raise _error("result_not_ready", "任务尚未成功完成")
        return await _with_result(runtime, identity, task)

    @server.tool()
    async def cancel_job(job_id: str, ctx: Context | None = None) -> dict[str, Any]:
        """取消任务。"""
        identity = await _identity(runtime, ctx)
        task = await _owned(runtime, identity, job_id)
        await asyncio.to_thread(runtime.queue.cancel, task.task_id)
        return _body(await asyncio.to_thread(runtime.queue.get, job_id) or task)

    @server.tool()
    async def list_jobs(
        cursor: str | None = None, limit: int = 20, ctx: Context | None = None
    ) -> dict[str, Any]:
        """列出本租户的任务，分页。"""
        identity = await _identity(runtime, ctx)
        tasks, next_cursor = await asyncio.to_thread(
            runtime.queue.list_tasks, identity.tenant_id, cursor, limit
        )
        return {
            "items": [
                {
                    "jobId": task.task_id,
                    "status": task.status,
                    "createdAt": task.created_at,
                    "finishedAt": task.finished_at,
                }
                for task in tasks
            ],
            "nextCursor": next_cursor,
        }

    @server.tool()
    async def health(ctx: Context | None = None) -> dict[str, Any]:
        """服务自省：版本、schema 版本与队列深度。"""
        await _identity(runtime, ctx)
        return {
            "status": "ok",
            "version": __version__,
            "schemaVersion": SCHEMA_VERSION,
            "queueDepth": await asyncio.to_thread(runtime.queue.depth),
        }

    return server


async def _owned(runtime: Any, identity: Any, job_id: str) -> Any:
    task = await asyncio.to_thread(runtime.queue.get, job_id)
    if task is None or task.tenant_id != identity.tenant_id:
        # 跨租户读一律 404，不泄露任务是否存在（ADR-007）
        raise _error("job_not_found", "任务不存在")
    return task


async def _with_result(runtime: Any, identity: Any, task: Any) -> dict[str, Any]:
    """内联结果直接给；外置结果由服务端从对象存储取回，不暴露存储端点。"""
    from pumice.storage import result_key

    body = _body(task)
    if task.result_ref:
        try:
            payload = await asyncio.to_thread(
                runtime.store.get, result_key(task.tenant_id, task.task_id)
            )
        except (FileNotFoundError, KeyError):
            raise _error("result_expired", "结果已过保留期并被回收") from None
        body["result"] = json.loads(payload)
    return body


def main() -> None:
    """`pumice-mcp`：stdio 传输入口。

    装一个不带 HTTP 面的 Runtime——stdio 场景只经工具调用，不需要监听端口。
    """
    from pumice.config import Settings
    from pumice.service.app import build_runtime

    settings = Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    runtime = build_runtime(settings)
    server = build_server(runtime)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
