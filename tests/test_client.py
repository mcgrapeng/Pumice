"""官方 Python SDK（NFR-API-3）。

SDK 打真服务：把 FastAPI 应用挂在 httpx 的 ASGI 传输上，SDK 走完整条 HTTP
路径（含认证头、multipart、202 轮询），不 mock 任何一层。
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from pumice.client import AsyncPumice, Job, JobFailed, Pumice, PumiceError
from pumice.schema import SCHEMA_VERSION

KEY_A = "key-a"
TXT = b"hello\nworld\n"


class _SyncASGI(httpx.BaseTransport):
    """httpx 的 ASGITransport 只支持异步；同步 SDK 测试要一个同步外壳。

    每个请求起一个临时事件循环跑 ASGI app——TestClient 已起过 lifespan，这里
    只负责单次请求。
    """

    def __init__(self, app) -> None:
        self._transport = httpx.ASGITransport(app=app)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        async def run() -> httpx.Response:
            response = await self._transport.handle_async_request(request)
            return httpx.Response(
                response.status_code,
                headers=response.headers,
                content=await response.aread(),
            )

        return asyncio.run(run())


def _sdk(client, **kwargs) -> Pumice:
    """把 SDK 接到已建好的 TestClient 应用上。

    TestClient 已经起过 lifespan（内嵌 worker 在跑），这里只换传输层，不重复
    启停应用。
    """
    sdk = Pumice("http://testserver", api_key=KEY_A, **kwargs)
    sdk._client = httpx.Client(
        transport=_SyncASGI(client.app),
        base_url="http://testserver",
        headers={"X-Pumice-Api-Key": KEY_A},
    )
    return sdk


def _async_sdk(client, **kwargs) -> AsyncPumice:
    sdk = AsyncPumice("http://testserver", api_key=KEY_A, **kwargs)
    sdk._client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client.app),
        base_url="http://testserver",
        headers={"X-Pumice-Api-Key": KEY_A},
    )
    return sdk


@pytest.fixture
def doc(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(TXT)
    return path


def test_credentials_are_required():
    with pytest.raises(ValueError):
        Pumice("http://testserver")


def test_parse_returns_parsed_file(client, doc):
    job = _sdk(client).parse(doc)

    assert job.status == "succeeded"
    assert job.result["schema_version"] == SCHEMA_VERSION
    assert [block["text"] for block in job.result["content"]] == ["hello", "world"]


def test_submit_returns_non_terminal_job(client, doc):
    job = _sdk(client).submit(doc)

    assert job.job_id
    assert job.operation_location == f"/v1/jobs/{job.job_id}"


def test_wait_polls_until_terminal(client, doc):
    sdk = _sdk(client)
    job = sdk.submit(doc)

    finished = sdk.wait(job.job_id, poll_interval_s=0.02)

    assert finished.terminal
    assert finished.status == "succeeded"


def test_wait_times_out_with_current_status(client, doc, monkeypatch):
    sdk = _sdk(client)
    job = sdk.submit(doc)
    monkeypatch.setattr("pumice.client.time.sleep", lambda _s: None)
    monkeypatch.setattr("pumice.client.time.monotonic", lambda: 0.0)

    # 超时消息里的状态是**刷新后**的状态（worker 可能已接手），
    # 不能拿提交时的快照去比对——那是两个不同时刻的值。
    with pytest.raises(TimeoutError) as exc:
        sdk.wait(job.job_id, timeout_s=0.0)

    message = str(exc.value)
    assert "未到终态" in message
    assert any(s in message for s in ("notStarted", "running"))


def test_idempotency_key_reuses_the_same_job(client, doc):
    sdk = _sdk(client)

    first = sdk.submit(doc, idempotency_key="same-key")
    second = sdk.submit(doc, idempotency_key="same-key")

    assert first.job_id == second.job_id


def test_result_endpoint_fetches_the_parsed_file(client, doc):
    sdk = _sdk(client)
    job = sdk.wait(sdk.submit(doc).job_id, poll_interval_s=0.02)

    fetched = sdk.result(job.job_id)

    assert fetched.result["schema_version"] == SCHEMA_VERSION


def test_cancel_returns_the_refreshed_job(client, doc):
    sdk = _sdk(client)
    job = sdk.submit(doc)

    canceled = sdk.cancel(job.job_id)

    assert canceled.job_id == job.job_id
    assert canceled.status in {"canceled", "succeeded"}


def test_jobs_lists_the_tenant_tasks(client, doc):
    sdk = _sdk(client)
    sdk.submit(doc)

    listing = sdk.jobs()

    assert len(listing["items"]) == 1
    assert listing["items"][0]["status"] in {"notStarted", "running", "succeeded"}


def test_health_and_version_are_reachable(client):
    sdk = _sdk(client)

    assert sdk.health()["status"] == "ok"
    assert sdk.version()["schemaVersion"] == SCHEMA_VERSION


def test_error_body_becomes_pumice_error(client):
    sdk = _sdk(client)

    with pytest.raises(PumiceError) as excinfo:
        sdk.get("no-such-job")

    assert excinfo.value.status_code == 404
    assert excinfo.value.code == "job_not_found"
    assert excinfo.value.request_id


def test_unsupported_format_raises_before_polling(client, tmp_path):
    path = tmp_path / "a.bin"
    path.write_bytes(b"\x00\x01\x02\x03")

    with pytest.raises(PumiceError) as excinfo:
        _sdk(client).submit(path)

    assert excinfo.value.code == "unsupported"


def test_failed_job_raises_job_failed_with_parse_code(client, doc):
    """空内容判失败（NFR-AVL-5）：SDK 要把解析错误码原样抛出来。"""
    path = doc.with_name("empty.txt")
    path.write_bytes(b"")

    with pytest.raises(JobFailed) as excinfo:
        _sdk(client).parse(path)

    assert excinfo.value.code in {"empty", "corrupt", "unsupported"}


def test_job_from_body_defaults_missing_fields():
    job = Job.from_body({"jobId": "x", "status": "running"})

    assert job.request_id == ""
    assert job.result is None
    assert job.warnings == ()
    assert not job.terminal


def test_external_result_ref_is_fetched(client, doc, monkeypatch):
    """结果超内联阈值时 body 里是外置引用，SDK 要再取一次才拿得到内容。"""
    sdk = _sdk(client)
    done = sdk.wait(sdk.submit(doc).job_id, poll_interval_s=0.02)
    calls: list[str] = []
    real_result = sdk.result

    def spy(job_id: str) -> Job:
        calls.append(job_id)
        return real_result(job_id)

    monkeypatch.setattr(sdk, "result", spy)
    ref = Job(
        job_id=done.job_id,
        status="succeeded",
        request_id=done.request_id,
        created_at=done.created_at,
        result={"location": f"/v1/jobs/{done.job_id}/result", "bytes": 2048, "expiresAt": ""},
    )

    finished = sdk._finish(ref)

    assert calls == [done.job_id]
    assert finished.result["schema_version"] == SCHEMA_VERSION


def test_async_parse_returns_parsed_file(client, doc):
    async def run() -> Job:
        async with _async_sdk(client) as sdk:
            return await sdk.parse(doc)

    job = asyncio.run(run())

    assert job.status == "succeeded"
    assert job.result["schema_version"] == SCHEMA_VERSION


def test_async_submit_and_wait(client, doc):
    async def run() -> Job:
        async with _async_sdk(client) as sdk:
            submitted = await sdk.submit(doc)
            return await sdk.wait(submitted.job_id, poll_interval_s=0.02)

    assert asyncio.run(run()).terminal
