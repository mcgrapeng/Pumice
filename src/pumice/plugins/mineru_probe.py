"""MinerU 版本探测：判断服务端是 3.x、4.0.x 还是 4.1+ wrapper。

判据全部来自 `docs/research/23-mineru-4x-contract-verified.md` §三（上游
tag 定点核验 + 用真实 `mineru.kit.file_parse.app.create_app` 跑请求矩阵）。

## 三种形态，不只是 3.x / 4.x 二分

| 形态 | 同步单文件端点 | 响应 |
|---|---|---|
| **3.x**（3.2.3–3.4.5） | `POST /file_parse`，multipart `files` + 9 表单字段 | JSON，`middle_json` 是**字符串** |
| **4.0.x**（4.0.0–4.0.12） | `POST /v1/file_parse`，选项走 **query**，multipart 仅 `files` | JSON |
| **4.1+ wrapper** | `POST /v1/file_parse`，multipart `file`（单数）+ 7 字段白名单 | **二进制附件**（ZIP） |

**4.0.x 是第三形态**：它的 `/v1/file_parse` 对任何非 `files` 的表单字段直接
拒（`task_api.py:213-219`），所以 3.x 载荷与 4.1+ 载荷**都跑不通**。探测到
就要明确报「不支持的 MinerU 版本」，不能静默当 3.x 试。

## 404 形状不能判版本

实测（等价 FastAPI app，与 4.5.1 `api_server.py:2128-2156` 同构）：路由未
命中一律是 Starlette 默认的 `404 {"detail":"Not Found"}`——**3.x 与 4.x 完全
相同**（handler 按异常类 MRO 查找，路由 404 抛的是
`starlette.exceptions.HTTPException`，注册不到 `fastapi.HTTPException`）。

可用判据只有**路径是否存在** + **成功响应的字段**。

## 为什么默认 3.x

- 3.x 载荷是唯一有联调记录的形态（且要求 ≥ 3.3.0，见 `mineru.py` 的版本归属
  更正）；4.x 分支是新增代码，尚未在真实实例上跑过。
- 探测失败意味着「连不上」或「对面不是 MinerU」——此时两种分支都会失败，
  回落到已有实现不引入新的失败模式。

## 探测是只读、无副作用的

只打 `GET /v1/health` / `GET /health` / `GET /openapi.json`，不创建任务。
`openapi.json` 两端都能用 `MINERU_API_ENABLE_FASTAPI_DOCS=0` 关掉，所以它
404 **不能**当否定证据——只在拿到时用。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pumice.errors import ParseError

logger = logging.getLogger("pumice.mineru.probe")

#: 探测单步超时（秒）。探测只是读能力端点，不该拖慢解析。
PROBE_TIMEOUT_S = 5.0

#: 4.x `/v1/health` 的 503 错误码（`api_server.py:887-897` `require_ready` +
#: `:1779-1782` `_ModelPreloadError`）。命中任一即「协议已识别、但服务不
#: 健康」——**分支仍选 4.x**，让路由降级 + 熔断，而不是回落到默认分支。
_ENGINE_ERROR_CODES = frozenset(
    {
        "engine_dead",
        "engine_unavailable",
        "model_preload_dependency_missing",
        "model_preload_files_missing",
        "model_preload_device_unavailable",
        "model_preload_failed",
        "task_timeout",
        "server_shutting_down",
    }
)

#: 探测结果。
V3 = "v3"
V4_WRAPPER = "v4"
V4_0 = "v4.0"
#: 4.1+ 的 api-server / Router：它们**没有**同步单文件端点，只有 Tasks。
#: 走它们得用异步 Tasks + 上传链接，超出本插件范围——明确报不支持。
V4_API_ONLY = "v4-api-only"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProbeResult:
    kind: str
    #: 探测到的版本字符串（拿不到就空）。
    version: str = ""
    #: 判据来源，供排障：health / openapi / 默认回落。
    evidence: str = ""


def base_url(service_url: str) -> str:
    """从 `PUMICE_MINERU_URL` 剥出服务根。

    用户可能填完整的 `/file_parse`（3.x 形态）或 `/v1/file_parse`（4.x 形态）
    甚至只填到端口——探测要打的是根路径上的能力端点，所以先规范化。
    """
    parts = urlsplit(service_url)
    path = parts.path or ""
    for suffix in ("/v1/file_parse", "/file_parse"):
        if path.rstrip("/").endswith(suffix):
            path = path.rstrip("/")[: -len(suffix)]
            break
    return urlunsplit((parts.scheme, parts.netloc, path.rstrip("/"), "", ""))


def probe(
    service_url: str,
    *,
    timeout_s: float = PROBE_TIMEOUT_S,
    transport: Any | None = None,
) -> ProbeResult:
    """探测服务端形态。**任何异常都收敛成 `UNKNOWN`**（探测失败不该让解析失败）。

    `transport` 是 `httpx` 的传输层注入点，测试用 `httpx.MockTransport` 喂
    各种响应组合——探测判据（401 / 503 / 405）必须能机械验证，不能靠真服务。

    顺序见 `docs/research/23-mineru-4x-contract-verified.md` §3.3：

    1. `GET /v1/health` —— 200 且 `features.task_output_formats` → 4.1+ api-server
       （**没有**同步单文件端点）；`features.output_formats` → 4.0.x；
       503 且 `error.code` 属引擎错误集 → **4.x 但不健康**（分支仍选 4.x）；
    2. `GET /health` —— 200 且含 `protocol_version` → 3.x；503 `{status:"unhealthy"}`
       → 3.x 但不健康；**401 `invalid_api_key` → 4.x（带 `--api-key`）**；
    3. `GET /openapi.json` —— `info.title == "MinerU File Parse"` → 4.1+ wrapper；
       paths 含 `/file_parse` 且无 `/v1/` 前缀 → 3.x 兜底确认；
    4. 方法探针 —— `GET /v1/file_parse` 拿到 `405 + Allow: POST` → wrapper；
       `GET /file_parse` 拿到 `405 + Allow: POST` → 3.x（不读 body、无副作用）；
    5. 全拿不到 → `UNKNOWN`，调用方按 3.x 走。

    ## 三条容易踩的判据

    - **401 不等于「不是 4.x」**：带 `--api-key` 的 4.x 上裸 `GET /health` 是
      **401 `invalid_api_key`** 而非 404（鉴权中间件在路由之前，`_PUBLIC_PATHS`
      只含 `/v1/health`）。把它当「不是 3.x」继续往下走就对了。
    - **503 不是「不是 MinerU」**：4.x 的 503 是 `{"error":{"code":…}}`（引擎
      错误），3.x 是 `{status:"unhealthy", error:<str>}`。两者都算「协议已识别、
      但服务不健康」——**保留分支选择结果**，让路由降级 + 熔断，而不是回落到
      默认分支（回落会让一次本该降级的请求变成误判版本）。
    - **`version` 数值不可信**：tag 名与 `version.py` 偏移（`3.2.3`→`3.2.2`、
      `3.4.5`→`3.4.4`）。判 3.x 只能靠 `protocol_version` 存在。
    """
    import httpx

    root = base_url(service_url)
    # `httpx.get()` 不接受 `transport`，只有 `Client` 接受——注入点要用 Client。
    # 用 `with` 保证连接池关闭（多处 return 都要走到 finally）。
    with httpx.Client(
        timeout=timeout_s,
        trust_env=False,
        follow_redirects=False,
        transport=transport,
    ) as client:

        def get(path: str) -> tuple[int, Any, str] | None:
            """返回 (状态码, 响应体或 None, Allow 头)。网络失败返回 None。"""
            try:
                response = client.get(f"{root}{path}")
            except (httpx.HTTPError, OSError) as exc:
                logger.debug("mineru.probe_failed path=%s error=%s", path, exc)
                return None
            body: Any = None
            try:
                body = response.json()
            except (ValueError, json.JSONDecodeError):
                body = None
            return response.status_code, body, response.headers.get("allow", "")

        def error_code(body: Any) -> str:
            """4.x 的错误体是 `{"error": {"code": …}}`。"""
            if isinstance(body, dict):
                error = body.get("error")
                if isinstance(error, dict):
                    return str(error.get("code") or "")
            return ""

        # 1. /v1/health —— 4.x 才有（且是 4.x 的公开路径，不会 401）
        got = get("/v1/health")
        if got is not None:
            status, body, _ = got
            if status == 200 and isinstance(body, dict):
                features = body.get("features")
                version = str(body.get("version") or "")
                if isinstance(features, dict):
                    if "task_output_formats" in features:
                        # 4.1+ api-server / Router：只有 Tasks，没有同步单文件。
                        return ProbeResult(
                            V4_API_ONLY,
                            version,
                            "/v1/health.features.task_output_formats",
                        )
                    if "output_formats" in features:
                        return ProbeResult(
                            V4_0, version, "/v1/health.features.output_formats"
                        )
            elif status == 503 and error_code(body) in _ENGINE_ERROR_CODES:
                # 4.x 但引擎不健康：分支仍选 4.x，让路由降级 + 熔断。
                return ProbeResult(
                    V4_API_ONLY, "", f"/v1/health 503 {error_code(body)}"
                )
            elif status == 401:
                # 4.x 的公开路径不会 401——多半是反向代理在拦。继续第 2 步。
                logger.debug("mineru.probe /v1/health 401：反向代理可能拦了探测")

        # 2. /health —— 3.x 才有
        got = get("/health")
        if got is not None:
            status, body, _ = got
            if status == 200 and isinstance(body, dict):
                if "protocol_version" in body:
                    return ProbeResult(
                        V3, str(body.get("version") or ""), "/health.protocol_version"
                    )
            elif status == 503 and isinstance(body, dict) and body.get("status") == "unhealthy":
                # 3.x 但不健康：分支仍选 3.x。
                return ProbeResult(
                    V3, str(body.get("version") or ""), "/health 503 unhealthy"
                )
            elif status == 401 and error_code(body) == "invalid_api_key":
                # 带 --api-key 的 4.x：健康端点在 /v1/health（但上面没探到，
                # 说明它可能没暴露）。至少确定「不是 3.x」。
                return ProbeResult(V4_API_ONLY, "", "/health 401 invalid_api_key")

        # 3. openapi.json —— 两端都能关掉，404 不能当否定证据
        got = get("/openapi.json")
        if got is not None and got[0] == 200 and isinstance(got[1], dict):
            spec = got[1]
            info = spec.get("info")
            paths = spec.get("paths")
            if isinstance(info, dict) and info.get("title") == "MinerU File Parse":
                return ProbeResult(
                    V4_WRAPPER, str(info.get("version") or ""), "openapi.info.title"
                )
            if isinstance(paths, dict):
                if "/v1/file_parse" in paths:
                    return ProbeResult(V4_WRAPPER, "", "openapi.paths[/v1/file_parse]")
                if "/file_parse" in paths:
                    return ProbeResult(V3, "", "openapi.paths[/file_parse]")

        # 4. 方法探针 —— 405 + Allow 只在路由存在但方法不匹配时出现。
        # GET 不读 body、不落盘，无副作用。
        got = get("/v1/file_parse")
        if got is not None and got[0] == 405 and "POST" in got[2].upper():
            return ProbeResult(V4_WRAPPER, "", "405 Allow:POST /v1/file_parse")
        got = get("/file_parse")
        if got is not None and got[0] == 405 and "POST" in got[2].upper():
            return ProbeResult(V3, "", "405 Allow:POST /file_parse")

    return ProbeResult(UNKNOWN, "", "默认回落")


def require_supported(result: ProbeResult) -> str:
    """把探测结果收敛成「用哪个客户端」或明确的失败。

    `UNKNOWN` 按 3.x 走——见模块 docstring「为什么默认 3.x」。
    """
    if result.kind in (V3, UNKNOWN):
        return V3
    if result.kind == V4_WRAPPER:
        return V4_WRAPPER
    if result.kind == V4_0:
        raise ParseError(
            "unsupported",
            "MinerU 4.0.x 的同步端点选项走 query，与本插件支持的两种形态都不兼容"
            "（3.x 用表单字段、4.1+ 用 7 字段白名单）。请升到 4.1+ 并用 "
            "`mineru-kit file-parse-server`，或降到 3.3+。",
        )
    raise ParseError(
        "unsupported",
        "MinerU 4.1+ 的 api-server / Router 没有同步单文件端点（只有异步 Tasks）。"
        "请改用 `mineru-kit file-parse-server`。",
    )
