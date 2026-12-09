"""MCP 面的验收（NFR-API-2 / ADR-013）。

M4 验收第三条：两种传输都能列工具并调用。两种传输各走真实客户端——不拿
`FastMCP.call_tool` 直接调糊过去，因为那样测不到传输层本身。
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import time
from pathlib import Path

import pytest

from pumice.auth import Authenticator
from pumice.config import Settings
from pumice.service.app import build_runtime

API_KEY = "key-a"
TOOL_NAMES = {
    "parse_document",
    "submit_document",
    "get_job",
    "get_result",
    "cancel_job",
    "list_jobs",
    "health",
}


def _runtime(tmp_path: Path):
    settings = Settings(data_dir=tmp_path / "data")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    auth = Authenticator(
        api_keys={API_KEY: ("tenant-a", "a")},
        quotas={},
    )
    return build_runtime(settings, auth)


def _structured(result) -> dict:
    """进程内调用返回 `(content, structured)`；客户端返回 `CallToolResult`。"""
    if isinstance(result, tuple):
        return result[1]
    if result.structuredContent is not None:
        return result.structuredContent
    return json.loads("".join(block.text for block in result.content))


def _error_code(exc: Exception) -> str:
    """ToolError 的文本里嵌着结构化错误体。"""
    text = str(exc)
    start = text.index("{")
    return json.loads(text[start:])["error"]["code"]


# --- 工具集与 REST 端点同构 ---------------------------------------------


def test_tool_set_matches_the_declared_endpoint_map(tmp_path):
    """ADR-013 §一：工具集不多不少。REST 没有的能力 MCP 也不许有。"""
    from pumice.mcp_server import TOOL_ENDPOINTS, build_server

    server = build_server(_runtime(tmp_path))
    names = {tool.name for tool in asyncio.run(server.list_tools())}

    assert names == set(TOOL_ENDPOINTS) == TOOL_NAMES


def test_every_tool_maps_to_a_real_rest_endpoint(tmp_path):
    """工具声明的端点必须在 OpenAPI 里存在，否则工具集与 REST 面漂移了。"""
    from pumice.mcp_server import TOOL_ENDPOINTS
    from pumice.service.app import create_app

    schema = create_app(Settings(data_dir=tmp_path / "data")).openapi()
    for tool, endpoint in TOOL_ENDPOINTS.items():
        method, path = endpoint.split(" ", 1)
        assert path in schema["paths"], f"{tool} 指向不存在的 {path}"
        assert method.lower() in schema["paths"][path], f"{tool} 的 {method} 未声明"


# --- stdio 传输 ----------------------------------------------------------


def test_stdio_transport_lists_tools_and_calls_one(tmp_path):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    auth_file = tmp_path / "auth.json"
    auth_file.write_text(
        json.dumps({"api_keys": {API_KEY: {"tenant_id": "tenant-a", "label": "a"}}})
    )
    env = {
        "PYTHONPATH": os.pathsep.join(
            [str(Path("src").resolve()), os.environ.get("PYTHONPATH", "")]
        ),
        "PUMICE_DATA_DIR": str(tmp_path / "data"),
        "PUMICE_AUTH_FILE": str(auth_file),
        "PUMICE_API_KEY": API_KEY,
        "PATH": os.environ.get("PATH", ""),
    }

    async def go() -> tuple[set[str], dict]:
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "pumice.mcp_server"], env=env
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                called = await session.call_tool("health", {})
                return {tool.name for tool in listed.tools}, _structured(called)

    names, health = asyncio.run(go())

    assert names == TOOL_NAMES
    assert health["status"] == "ok"
    assert health["schemaVersion"]


# --- streamable HTTP 传输 ------------------------------------------------


def test_streamable_http_transport_lists_tools_and_calls_one(tmp_path):
    """挂在服务进程的 `/mcp`，与 `/v1/*` 同端口同 uvicorn。

    得起真端口：MCP 客户端是真 HTTP 请求，`TestClient` 的 ASGI 直通接不到。
    """
    import socket
    import threading

    import uvicorn
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    from pumice.service.app import create_app

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    settings = Settings(data_dir=tmp_path / "data")
    app = create_app(settings, Authenticator(api_keys={API_KEY: ("tenant-a", "a")}))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, "uvicorn 没起来"

    async def go() -> tuple[set[str], dict]:
        async with streamablehttp_client(
            f"http://127.0.0.1:{port}/mcp/", headers={"X-Pumice-Api-Key": API_KEY}
        ) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                called = await session.call_tool("health", {})
                return {tool.name for tool in listed.tools}, _structured(called)

    try:
        names, health = asyncio.run(go())
    finally:
        server.should_exit = True
        thread.join(timeout=10)

    assert names == TOOL_NAMES
    assert health["status"] == "ok"


# --- 认证与租户隔离（ADR-007）-------------------------------------------


def test_tools_reject_calls_without_credentials(tmp_path, monkeypatch):
    """没凭证一律拒绝，返回稳定错误码，密钥不进返回体。"""
    from pumice.mcp_server import build_server

    monkeypatch.delenv("PUMICE_API_KEY", raising=False)
    monkeypatch.delenv("PUMICE_TOKEN", raising=False)
    server = build_server(_runtime(tmp_path))

    with pytest.raises(Exception) as caught:
        asyncio.run(server.call_tool("health", {}))

    assert _error_code(caught.value) == "missing_credentials"
    assert API_KEY not in str(caught.value)


def test_tools_reject_a_wrong_key(tmp_path, monkeypatch):
    from pumice.mcp_server import build_server

    monkeypatch.setenv("PUMICE_API_KEY", "wrong-key")
    server = build_server(_runtime(tmp_path))

    with pytest.raises(Exception) as caught:
        asyncio.run(server.call_tool("health", {}))

    assert _error_code(caught.value) == "invalid_credentials"
    assert "wrong-key" not in str(caught.value)


def test_cross_tenant_read_is_not_found(tmp_path, monkeypatch):
    """跨租户读一律 404 语义，不泄露任务是否存在（ADR-007）。"""
    from pumice.mcp_server import build_server

    runtime = _runtime(tmp_path)
    server = build_server(runtime)
    monkeypatch.setenv("PUMICE_API_KEY", API_KEY)

    payload = base64.b64encode(b"hello").decode()
    submitted = _structured(
        asyncio.run(
            server.call_tool(
                "submit_document", {"file_name": "a.txt", "content_base64": payload}
            )
        )
    )

    other = build_runtime(
        Settings(data_dir=tmp_path / "data"),
        Authenticator(api_keys={"key-b": ("tenant-b", "b")}),
    )
    monkeypatch.setenv("PUMICE_API_KEY", "key-b")
    with pytest.raises(Exception) as caught:
        asyncio.run(build_server(other).call_tool("get_job", {"job_id": submitted["jobId"]}))

    assert _error_code(caught.value) == "job_not_found"
