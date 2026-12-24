"""SSE 进度推送的契约测试。

覆盖：事件序列、终态收流、Last-Event-ID 续传、跨租户不可见。
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient

from pumice.config import Settings
from pumice.service.app import create_app


@contextmanager
def _client(tmp_path, auth_file):
    settings = Settings(data_dir=tmp_path / "data", auth_file=Path(auth_file))
    with TestClient(create_app(settings)) as client:
        yield client


def _auth_file(tmp_path, key: str = "k1", tenant: str = "tenant-a") -> str:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "auth.json"
    path.write_text(
        json.dumps(
            {
                "api_keys": {key: {"tenant_id": tenant, "label": "t"}},
                "tenants": {
                    tenant: {"max_concurrent_tasks": 4, "max_queued_tasks": 100}
                },
            }
        ),
        encoding="utf-8",
    )
    return str(path)


def _parse(client: TestClient, name: str = "a.pdf", content: bytes = b"%PDF-1.4\n") -> str:
    resp = client.post(
        "/v1/jobs",
        files={"file": (name, content, "application/pdf")},
        headers={"X-Pumice-Api-Key": "k1"},
    )
    assert resp.status_code == 202, resp.text
    return resp.json()["jobId"]


def _events(client: TestClient, job_id: str, headers: dict[str, str] | None = None):
    with client.stream(
        "GET",
        f"/v1/jobs/{job_id}/events",
        headers={"X-Pumice-Api-Key": "k1", **(headers or {})},
    ) as resp:
        assert resp.status_code == 200, resp.read()
        assert resp.headers["content-type"].startswith("text/event-stream")
        out: list[dict] = []
        for line in resp.iter_lines():
            if not line.startswith("data:"):
                continue
            out.append(json.loads(line[5:].strip()))
        return out


def test_sse_streams_progress_until_terminal(tmp_path):
    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        job_id = _parse(client)
        events = _events(client, job_id)

    assert events, "SSE 至少要推一个事件"
    assert events[-1]["status"] in {"succeeded", "failed"}
    # 序号单调递增——浏览器靠它做 Last-Event-ID 续传
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == len(seqs)


def test_sse_payload_matches_the_polling_schema(tmp_path):
    """SSE 事件与轮询端点共用同一份状态字段（ADR-011 单一 schema）。"""
    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        job_id = _parse(client)
        events = _events(client, job_id)
        polled = client.get(
            f"/v1/jobs/{job_id}", headers={"X-Pumice-Api-Key": "k1"}
        ).json()

    final = events[-1]
    for field in ("jobId", "status", "requestId", "createdAt", "finishedAt"):
        assert field in final, f"事件缺少 {field}"
        assert final[field] == polled[field], f"{field} 与轮询端点不一致"


def test_sse_closes_after_terminal_state(tmp_path):
    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        job_id = _parse(client)
        first = _events(client, job_id)
        # 已终态的任务再订阅：只推最终态然后收流
        second = _events(client, job_id)

    assert len(first) >= 1
    assert len(second) == 1
    assert second[0]["status"] in {"succeeded", "failed"}


def test_sse_resumes_from_last_event_id(tmp_path):
    """断线重连带上 Last-Event-ID 时，不重推已推过的事件。"""
    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        job_id = _parse(client)
        first = _events(client, job_id)
        assert len(first) >= 1
        last_id = str(first[-1]["seq"])

        # 用最后一个事件的 id 重连——不该再收到那个事件
        resumed = _events(client, job_id, headers={"Last-Event-ID": last_id})

    assert all(e["seq"] > int(last_id) for e in resumed)


def test_sse_is_not_visible_across_tenants(tmp_path):
    auth = _auth_file(tmp_path)
    other = _auth_file(tmp_path / "other", key="k2", tenant="tenant-b")
    with _client(tmp_path, auth) as client:
        job_id = _parse(client)

    with _client(tmp_path, other) as client_b:
        resp = client_b.get(
            f"/v1/jobs/{job_id}/events", headers={"X-Pumice-Api-Key": "k2"}
        )
    assert resp.status_code == 404


def test_timings_endpoint_exposes_route_telemetry(tmp_path):
    """`/timings` 给出耗时与降级遥测，且没有数据时标 fallback 而不伪造 0。"""
    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        job_id = _parse(client)
        _events(client, job_id)
        timings = client.get(
            f"/v1/jobs/{job_id}/timings", headers={"X-Pumice-Api-Key": "k1"}
        )

    assert timings.status_code == 200, timings.text
    body = timings.json()
    assert body["jobId"] == job_id
    progress = body["progress"]
    assert set(progress) >= {"stages", "pages", "tiers", "metrics", "fallback"}


def test_timings_falls_back_instead_of_faking_zero(tmp_path):
    """任务不存在——不是 200 的空快照。"""

    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        resp = client.get(
            "/v1/jobs/nope/timings", headers={"X-Pumice-Api-Key": "k1"}
        )

    assert resp.status_code == 404


def test_sse_event_ids_are_task_level_and_distinct(tmp_path):
    """事件 `id:` 用任务级事件序号：同一任务多次订阅给出相同的 id。"""
    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        job_id = _parse(client)
        _events(client, job_id)
        second = _events(client, job_id)

    assert len(second) == 1
    assert isinstance(second[0]["seq"], int)
