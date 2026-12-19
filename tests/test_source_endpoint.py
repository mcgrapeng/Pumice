"""原文取回端点（`retainSource` + `GET /v1/jobs/{id}/source`）。

原文默认不留存——ADR-012 决策 3 说原始文档是客户最敏感的数据，最小化
留存。请求方显式要 `retainSource` 时才保留，保留期与结果一致。

这个端点是「解析结果 ↔ 原文对照」界面的原料：前端用 pdf.js 渲染原文档，
把解析出的块 bbox（0..1 归一化）叠上去。
"""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

KEY_A = "key-a"
KEY_B = "key-b"
TXT = b"hello\nworld\n"


def _post(
    client: TestClient,
    path: str,
    key: str = KEY_A,
    data: bytes = TXT,
    retain: bool | None = None,
):
    headers = {"X-Pumice-Api-Key": key}
    files = {"file": ("a.txt", data, "text/plain")}
    form = {}
    if retain is not None:
        form["retainSource"] = "true" if retain else "false"
    return client.post(path, files=files, headers=headers, data=form)


def _wait_terminal(client: TestClient, job_id: str, key: str = KEY_A) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        payload = client.get(
            f"/v1/jobs/{job_id}", headers={"X-Pumice-Api-Key": key}
        ).json()
        if payload["status"] in {"succeeded", "failed", "canceled"}:
            return payload
        time.sleep(0.05)
    raise AssertionError(f"任务 {job_id} 30s 内未到终态")


def test_source_is_not_retained_by_default(client: TestClient):
    """默认不留存原文——取回要给出明确的 404 与稳定错误码。"""
    response = _post(client, "/v1/jobs")
    assert response.status_code == 202
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    source = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert source.status_code == 404
    assert source.json()["error"]["code"] == "source_not_retained"


def test_source_is_retained_when_requested(client: TestClient):
    """显式请求保留后，原文能原样取回。"""
    response = _post(client, "/v1/jobs", retain=True)
    assert response.status_code == 202
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    source = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert source.status_code == 200
    assert source.content == TXT


def test_source_requires_credentials(client: TestClient):
    response = _post(client, "/v1/jobs", retain=True)
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    source = client.get(f"/v1/jobs/{job_id}/source")
    assert source.status_code == 401


def test_source_is_not_visible_across_tenants(client: TestClient):
    """跨租户不可见——A 租户的任务，原文不能被 B 租户取走。

    跨租户返回 `job_not_found`（任务本身不可见），与「任务可见但没保留原文」
    的 `source_not_retained` 是两回事——断言错误码才能区分，否则这个测试
    在「端点恒返回 404」时也会通过。
    """
    response = _post(client, "/v1/jobs", key=KEY_A, retain=True)
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id, key=KEY_A)

    # 同租户能取到——先确认原文确实被保留了。
    own = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert own.status_code == 200

    source = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_B}
    )
    assert source.status_code == 404
    assert source.json()["error"]["code"] == "job_not_found"


def test_retain_source_false_is_parsed_as_false(client: TestClient):
    """表单里显式给 false 不该被当成真。"""
    response = _post(client, "/v1/jobs", retain=False)
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    source = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert source.status_code == 404


def test_source_response_has_safe_headers(client: TestClient):
    """响应头不能被文件名注入。"""
    response = _post(client, "/v1/jobs", retain=True)
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    source = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert source.headers["x-content-type-options"] == "nosniff"
    disposition = source.headers["content-disposition"]
    assert "\n" not in disposition
    assert "\r" not in disposition


def test_sync_parse_accepts_retain_source(client: TestClient):
    """同步端点同样接受该参数。"""
    response = _post(client, "/v1/parse", retain=True)
    assert response.status_code == 200
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    source = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert source.status_code == 200
    assert source.content == TXT


def test_json_entry_accepts_retain_source(client: TestClient):
    """JSON 入口也支持该字段。"""
    import base64

    response = client.post(
        "/v1/jobs",
        json={
            "fileName": "a.txt",
            "contentBase64": base64.b64encode(TXT).decode(),
            "retainSource": True,
        },
        headers={"X-Pumice-Api-Key": KEY_A},
    )
    assert response.status_code == 202
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    source = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert source.status_code == 200
    assert source.content == TXT


def test_source_key_is_tenant_scoped():
    """原文的存储 key 必须带租户前缀——跨租户不可见的存储层落点。"""
    from pumice.storage import source_key

    assert source_key("tenant-a", "job-1") == "inputs/tenant-a/job-1"
    assert source_key("tenant-a", "job-1") != source_key("tenant-b", "job-1")


def test_source_prefix_differs_from_result_prefix():
    """输入与结果分前缀存（ADR-012 决策 3）——两者销毁时机不同。"""
    from pumice.storage import result_key, source_key

    assert source_key("t", "j").startswith("inputs/")
    assert result_key("t", "j").startswith("results/")


def test_queue_migration_adds_retain_source_column(tmp_path):
    """老库升级时补列——否则 INSERT 直接报错。"""
    import sqlite3

    from pumice.queue import DbTaskQueue

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE tasks (
            task_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL,
            request_id TEXT NOT NULL, endpoint TEXT NOT NULL,
            status TEXT NOT NULL, plugin TEXT NOT NULL, format TEXT NOT NULL,
            file_name TEXT NOT NULL, input_path TEXT NOT NULL,
            input_bytes INTEGER NOT NULL, param_fingerprint TEXT NOT NULL,
            idempotency_key TEXT, result_inline TEXT, result_ref TEXT,
            error_code TEXT, error_message TEXT, warnings TEXT NOT NULL DEFAULT '[]',
            lease_owner TEXT, lease_expires_at REAL, created_at REAL NOT NULL,
            started_at REAL, finished_at REAL
        )
        """
    )
    conn.commit()
    conn.close()

    DbTaskQueue(db_path)
    conn = sqlite3.connect(db_path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
    conn.close()
    assert "retain_source" in columns


def test_queue_migration_is_idempotent(tmp_path):
    """迁移每次启动都跑，必须幂等。"""
    from pumice.queue import DbTaskQueue

    db_path = tmp_path / "tasks.db"
    DbTaskQueue(db_path)
    DbTaskQueue(db_path)
    DbTaskQueue(db_path)
