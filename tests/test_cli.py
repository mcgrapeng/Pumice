"""命令行客户端（NFR-API-4）。

CLI 打真服务：同一个 `_SyncASGI` 外壳把 FastAPI 应用挂到 SDK 上，`main()` 走完整
条路径（含凭证、multipart、轮询），只断言退出码与 stdout 的 JSON 形状。
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from pumice.cli import (
    EXIT_JOB_FAILED,
    EXIT_OK,
    EXIT_REJECTED,
    EXIT_TIMEOUT,
    EXIT_USAGE,
    main,
)
from pumice.client import Pumice
from pumice.schema import SCHEMA_VERSION

KEY_A = "key-a"
TXT = b"hello\nworld\n"


class _SyncASGI(httpx.BaseTransport):
    """httpx 的 ASGITransport 只支持异步；CLI 用的同步 SDK 需要一个同步外壳。"""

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


@pytest.fixture
def cli(client, monkeypatch):
    """让 CLI 建的 SDK 打到测试应用上，凭证从环境读。"""
    real_init = Pumice.__init__

    def patched(self, base_url, **kwargs):
        real_init(self, "http://testserver", **kwargs)
        self._client = httpx.Client(
            transport=_SyncASGI(client.app),
            base_url="http://testserver",
            headers={"X-Pumice-Api-Key": KEY_A},
        )

    monkeypatch.setattr(Pumice, "__init__", patched)
    monkeypatch.setenv("PUMICE_API_KEY", KEY_A)
    monkeypatch.setenv("PUMICE_URL", "http://testserver")

    def run(*argv: str) -> tuple[int, dict]:
        out: list[str] = []
        monkeypatch.setattr("pumice.cli._emit", lambda payload: out.append(json.dumps(payload)))
        code = main(list(argv))
        return code, json.loads(out[-1]) if out else {}

    return run


@pytest.fixture
def doc(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(TXT)
    return path


def test_parse_prints_the_job(cli, doc):
    code, payload = cli("parse", str(doc))

    assert code == EXIT_OK
    assert payload["status"] == "succeeded"
    assert payload["result"]["schema_version"] == SCHEMA_VERSION


def test_parse_writes_result_to_file(cli, doc, tmp_path):
    out = tmp_path / "out.json"

    code, payload = cli("parse", str(doc), "--output", str(out))

    assert code == EXIT_OK
    assert payload["written"] == str(out)
    assert json.loads(out.read_text(encoding="utf-8"))["schema_version"] == SCHEMA_VERSION


def test_submit_then_get_and_result(cli, doc):
    code, submitted = cli("submit", str(doc))
    assert code == EXIT_OK

    _, fetched = cli("get", submitted["jobId"])
    assert fetched["jobId"] == submitted["jobId"]

    cli("wait", submitted["jobId"], "--poll", "0.02")
    _, result = cli("result", submitted["jobId"])
    assert result["result"]["schema_version"] == SCHEMA_VERSION


def test_wait_reaches_terminal_state(cli, doc):
    _, submitted = cli("submit", str(doc))

    code, payload = cli("wait", submitted["jobId"], "--poll", "0.02")

    assert code == EXIT_OK
    assert payload["status"] in {"succeeded", "failed", "canceled"}


def test_wait_times_out(cli, doc, monkeypatch):
    """轮询超时要退出码 4，且错误体里带当前状态。"""
    _, submitted = cli("submit", str(doc))
    monkeypatch.setattr("pumice.client.time.sleep", lambda _s: None)
    monkeypatch.setattr("pumice.client.time.monotonic", lambda: 0.0)

    code, payload = cli("wait", submitted["jobId"], "--wait", "0")

    assert code == EXIT_TIMEOUT
    assert payload["error"]["code"] == "client_timeout"
    # 报错带的是超时那一刻刷新的状态，不是提交时的快照——worker 可能
    # 已经接手任务，提交时的 initialStatus 未必还是当前状态。
    assert "未到终态" in payload["error"]["message"]
    assert "当前" in payload["error"]["message"]


def test_cancel_reports_the_refreshed_job(cli, doc):
    _, submitted = cli("submit", str(doc))

    code, payload = cli("cancel", submitted["jobId"])

    assert code == EXIT_OK
    assert payload["status"] in {"canceled", "succeeded"}


def test_jobs_lists_the_tenant_tasks(cli, doc):
    cli("submit", str(doc))

    code, payload = cli("jobs")

    assert code == EXIT_OK
    assert len(payload["items"]) == 1


def test_health_and_version(cli):
    assert cli("health")[1]["status"] == "ok"
    assert cli("version")[1]["schemaVersion"] == SCHEMA_VERSION


def test_failed_job_exits_1_with_parse_code(cli, tmp_path):
    path = tmp_path / "empty.txt"
    path.write_bytes(b"")

    code, payload = cli("parse", str(path))

    assert code == EXIT_JOB_FAILED
    assert payload["error"]["code"] in {"empty", "corrupt", "unsupported"}


def test_server_rejection_exits_3(cli):
    code, payload = cli("get", "no-such-job")

    assert code == EXIT_REJECTED
    assert payload["error"]["status"] == 404
    assert payload["error"]["code"] == "job_not_found"


def test_missing_credentials_are_reported_as_usage(cli, monkeypatch):
    monkeypatch.delenv("PUMICE_API_KEY", raising=False)
    monkeypatch.delenv("PUMICE_TOKEN", raising=False)

    code, payload = cli("health")

    assert code == EXIT_USAGE
    assert payload["error"]["code"] == "usage"


def test_batch_parses_every_match(cli, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_bytes(TXT)
    (tmp_path / "b.txt").write_bytes(TXT)

    code, payload = cli("batch", "*.txt", "--output-dir", "out")

    assert code == EXIT_OK
    assert payload["total"] == 2
    assert payload["failed"] == 0
    assert (tmp_path / "out" / "a.json").exists()


def test_batch_keeps_going_past_a_bad_file(cli, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_bytes(TXT)
    (tmp_path / "empty.txt").write_bytes(b"")

    code, payload = cli("batch", "*.txt")

    assert code == EXIT_JOB_FAILED
    assert payload["total"] == 2
    assert payload["failed"] == 1


def test_batch_without_matches_exits_2(cli, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    code, payload = cli("batch", "*.pdf")

    assert code == EXIT_USAGE
    assert payload["error"]["code"] == "usage"


def test_unknown_subcommand_exits_2(cli):
    with pytest.raises(SystemExit) as excinfo:
        main(["nope"])

    assert excinfo.value.code == 2
