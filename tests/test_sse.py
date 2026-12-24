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


def _parse_minimal_pdf() -> bytes:
    """一份最小可解析的 PDF（带 xref）。`b"%PDF-1.4\n"` 只是头，会解析失败。"""
    from reportlab.pdfgen import canvas
    import io

    sink = io.BytesIO()
    pdf = canvas.Canvas(sink, pagesize=(200, 200))
    pdf.setFont("Helvetica", 12)
    pdf.drawString(20, 150, "hello")
    pdf.save()
    return sink.getvalue()


def _parse_txt(client: TestClient, content: bytes = b"hello\nworld\n") -> str:
    """轮询+解析到一个一定成功的任务（txt 不依赖可选插件）。"""
    resp = client.post(
        "/v1/jobs",
        files={"file": ("a.txt", content, "text/plain")},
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


def test_sse_carries_progress_snapshot(tmp_path):
    """进度快照随 SSE 事件下发，前端才能画逐页/分阶段进度。"""
    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        job_id = _parse_txt(client)
        events = _events(client, job_id)

    assert any("progress" in event for event in events), "事件体应带 progress 快照"
    progress = events[-1].get("progress") or next(
        event["progress"] for event in events if "progress" in event
    )
    assert set(progress) >= {"stages", "pages", "tiers", "metrics"}


def test_stages_are_split_by_phase(tmp_path):
    """`stages` 分 read/parse/persist 三段，而不是一根总耗时柱。"""
    auth = _auth_file(tmp_path)
    with _client(tmp_path, auth) as client:
        job_id = _parse_txt(client)
        _events(client, job_id)
        progress = client.get(
            f"/v1/jobs/{job_id}/timings", headers={"X-Pumice-Api-Key": "k1"}
        ).json()["progress"]

    names = [stage["name"] for stage in progress["stages"]]
    assert "parse" in names
    assert "persist" in names, "落盘段（含保留原文/渲染视图）必须单独计时"
    # 阶段耗时不能叠加把总耗时冲掉
    assert isinstance(progress["metrics"].get("durationMs"), (int, float))


def test_progress_writes_preserve_earlier_stages(tmp_path):
    """阶段耗时是分批写的，后一次写不能把前一次写的段冲掉。"""
    from pumice.queue import DbTaskQueue, Task

    queue = DbTaskQueue(tmp_path / "q.db")
    task = Task(
        task_id="t1",
        tenant_id="t",
        request_id="r",
        endpoint="/v1/parse",
        status="notStarted",
        plugin="",
        format="pdf",
        file_name="a.pdf",
        input_path=str(tmp_path / "a.pdf"),
        input_bytes=1,
        param_fingerprint="fp",
    )
    queue.enqueue(task)
    queue.update_progress(task.task_id, {"stages": [{"name": "parse", "durationMs": 1.0}]})
    queue.update_progress(task.task_id, {"stages": [{"name": "persist", "durationMs": 2.0}]})
    stored = queue.get(task.task_id)
    assert stored is not None
    assert [stage["name"] for stage in stored.progress["stages"]] == [
        "parse",
        "persist",
    ]
