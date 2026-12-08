"""官方 Python 客户端（NFR-API-3）。

只做三件事：把文件交给服务端、按 `Operation-Location` 轮询到终态、把结果取回。
不缓存、不重试提交、不解释业务语义——那些归调用方，因为幂等键与退避策略是
业务决定，不是 SDK 决定。

传输用 `httpx`（`pip install pumice[client]`）：同步与异步客户端共用同一个
`httpx.Client` / `httpx.AsyncClient`，不另引一套 HTTP 栈。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

TERMINAL_STATUSES = frozenset({"succeeded", "failed", "canceled"})
DEFAULT_POLL_INTERVAL_S = 1.0
DEFAULT_TIMEOUT_S = 120.0


class PumiceError(Exception):
    """服务端返回的错误体。`code` 是稳定字符串，调用方按它分支。"""

    def __init__(self, status_code: int, code: str, message: str, request_id: str = "") -> None:
        super().__init__(f"[{status_code}] {code}: {message}")
        self.status_code = status_code
        self.code = code
        self.message = message
        self.request_id = request_id


class JobFailed(PumiceError):
    """任务终态是 failed。解析错误码在 `code` 里（encrypted / corrupt / …）。"""

    def __init__(self, code: str, message: str, request_id: str = "") -> None:
        super().__init__(200, code, message, request_id)


@dataclass(frozen=True)
class Job:
    """一次解析任务的当前状态。`result` 是 Core Schema dict 或外置引用。"""

    job_id: str
    status: str
    request_id: str
    created_at: str
    finished_at: str | None = None
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    warnings: tuple[str, ...] = ()

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    @property
    def operation_location(self) -> str:
        return f"/v1/jobs/{self.job_id}"

    @classmethod
    def from_body(cls, body: dict[str, Any]) -> "Job":
        return cls(
            job_id=body["jobId"],
            status=body["status"],
            request_id=body.get("requestId", ""),
            created_at=body.get("createdAt", ""),
            finished_at=body.get("finishedAt"),
            result=body.get("result"),
            error=body.get("error"),
            warnings=tuple(body.get("warnings") or ()),
        )


class _Base:
    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        token: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        headers: dict[str, str] = {}
        if api_key:
            headers["X-Pumice-Api-Key"] = api_key
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if not headers:
            raise ValueError("api_key 与 token 至少给一个")
        self._client = self._build_client(base_url, headers, timeout)

    @staticmethod
    def _build_client(base_url: str, headers: dict[str, str], timeout: float) -> Any:
        raise NotImplementedError

    @staticmethod
    def _files(path: str | Path) -> dict[str, tuple[str, bytes, str]]:
        data = Path(path).read_bytes()
        return {"file": (Path(path).name, data, "application/octet-stream")}

    @staticmethod
    def _job(response: httpx.Response) -> Job:
        if response.status_code >= 400:
            raise _api_error(response)
        return Job.from_body(response.json())

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "_Base":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class Pumice(_Base):
    """同步客户端。"""

    @staticmethod
    def _build_client(base_url: str, headers: dict[str, str], timeout: float) -> Any:
        return httpx.Client(base_url=base_url, headers=headers, timeout=timeout)

    def parse(
        self,
        path: str | Path,
        *,
        plugin: str | None = None,
        idempotency_key: str | None = None,
        wait_s: float | None = None,
    ) -> Job:
        """提交并等到终态。`wait_s` 为 None 时一直轮询到终态。

        服务端同步窗口内没做完会回 202，这里一律按 202 处理：轮询到终态再取结果，
        不区分「还没跑完」和「跑完但结果太大」（ADR-011 §二）。
        """
        job = self.submit(path, plugin=plugin, idempotency_key=idempotency_key)
        return self.wait(job.job_id, timeout_s=wait_s)

    def submit(
        self,
        path: str | Path,
        *,
        plugin: str | None = None,
        idempotency_key: str | None = None,
    ) -> Job:
        """异步提交，立即返回未终态的任务。"""
        data: dict[str, str] = {}
        if plugin:
            data["plugin"] = plugin
        return self._job(
            self._client.post(
                "/v1/jobs",
                files=self._files(path),
                data=data or None,
                headers=_idempotency(idempotency_key),
            )
        )

    def get(self, job_id: str) -> Job:
        return self._job(self._client.get(f"/v1/jobs/{job_id}"))

    def result(self, job_id: str) -> Job:
        """取回结果。结果外置在对象存储时由服务端代理取回，不暴露存储端点。"""
        return self._job(self._client.get(f"/v1/jobs/{job_id}/result"))

    def cancel(self, job_id: str) -> Job:
        return self._job(self._client.delete(f"/v1/jobs/{job_id}"))

    def jobs(self, *, cursor: str | None = None, limit: int = 20) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        response = self._client.get("/v1/jobs", params=params)
        if response.status_code >= 400:
            raise _api_error(response)
        return response.json()

    def health(self) -> dict[str, Any]:
        return self._client.get("/v1/health").json()

    def version(self) -> dict[str, Any]:
        return self._client.get("/v1/version").json()

    def wait(
        self,
        job_id: str,
        *,
        timeout_s: float | None = None,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
    ) -> Job:
        """轮询到终态。终态是 failed 时抛 `JobFailed`，带解析错误码。"""
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        while True:
            job = self.get(job_id)
            if job.terminal:
                return self._finish(job)
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(f"任务 {job_id} 在 {timeout_s}s 内未到终态，当前 {job.status}")
            time.sleep(poll_interval_s)

    def _finish(self, job: Job) -> Job:
        if job.status == "failed":
            error = job.error or {}
            raise JobFailed(
                error.get("code", "internal"),
                error.get("message", ""),
                error.get("requestId", ""),
            )
        if job.status == "succeeded" and _is_result_ref(job.result):
            return self.result(job.job_id)
        return job


class AsyncPumice(_Base):
    """异步客户端。语义与同步版一致，只是不阻塞事件循环。"""

    @staticmethod
    def _build_client(base_url: str, headers: dict[str, str], timeout: float) -> Any:
        return httpx.AsyncClient(base_url=base_url, headers=headers, timeout=timeout)

    async def parse(
        self,
        path: str | Path,
        *,
        plugin: str | None = None,
        idempotency_key: str | None = None,
        wait_s: float | None = None,
    ) -> Job:
        job = await self.submit(path, plugin=plugin, idempotency_key=idempotency_key)
        return await self.wait(job.job_id, timeout_s=wait_s)

    async def submit(
        self,
        path: str | Path,
        *,
        plugin: str | None = None,
        idempotency_key: str | None = None,
    ) -> Job:
        data: dict[str, str] = {}
        if plugin:
            data["plugin"] = plugin
        return self._job(
            await self._client.post(
                "/v1/jobs",
                files=self._files(path),
                data=data or None,
                headers=_idempotency(idempotency_key),
            )
        )

    async def get(self, job_id: str) -> Job:
        return self._job(await self._client.get(f"/v1/jobs/{job_id}"))

    async def result(self, job_id: str) -> Job:
        return self._job(await self._client.get(f"/v1/jobs/{job_id}/result"))

    async def cancel(self, job_id: str) -> Job:
        return self._job(await self._client.delete(f"/v1/jobs/{job_id}"))

    async def jobs(self, *, cursor: str | None = None, limit: int = 20) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        response = await self._client.get("/v1/jobs", params=params)
        if response.status_code >= 400:
            raise _api_error(response)
        return response.json()

    async def health(self) -> dict[str, Any]:
        return (await self._client.get("/v1/health")).json()

    async def version(self) -> dict[str, Any]:
        return (await self._client.get("/v1/version")).json()

    async def wait(
        self,
        job_id: str,
        *,
        timeout_s: float | None = None,
        poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
    ) -> Job:
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        while True:
            job = await self.get(job_id)
            if job.terminal:
                return await self._finish(job)
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(f"任务 {job_id} 在 {timeout_s}s 内未到终态，当前 {job.status}")
            await asyncio.sleep(poll_interval_s)

    async def _finish(self, job: Job) -> Job:
        if job.status == "failed":
            error = job.error or {}
            raise JobFailed(
                error.get("code", "internal"),
                error.get("message", ""),
                error.get("requestId", ""),
            )
        if job.status == "succeeded" and _is_result_ref(job.result):
            return await self.result(job.job_id)
        return job

    async def close(self) -> None:  # type: ignore[override]
        await self._client.aclose()

    async def __aenter__(self) -> "AsyncPumice":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()


def _idempotency(key: str | None) -> dict[str, str] | None:
    return {"Idempotency-Key": key} if key else None


def _is_result_ref(result: dict[str, Any] | None) -> bool:
    """外置结果引用带 `location`；Core Schema 带 `schema_version`。"""
    return bool(result) and "location" in (result or {})


def _api_error(response: httpx.Response) -> PumiceError:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        error = {}
    return PumiceError(
        response.status_code,
        error.get("code", "internal"),
        error.get("message", response.text[:200]),
        error.get("requestId", ""),
    )
