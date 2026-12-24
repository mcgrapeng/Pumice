"""接入层契约测试（M1）。

覆盖 ADR-006 / ADR-007 / ADR-011 的验收点：认证与租户隔离、幂等、同步与
异步两条路径、两个 429 的区分、轮询恒 200。
"""

from __future__ import annotations

import base64
import time

from fastapi.testclient import TestClient

from pumice.schema import SCHEMA_VERSION

KEY_A = "key-a"
KEY_B = "key-b"
TXT = b"hello\nworld\n"


def _post(client: TestClient, path: str, key: str = KEY_A, data: bytes = TXT, **kwargs):
    headers = {"X-Pumice-Api-Key": key}
    headers.update(kwargs.pop("headers", {}))
    return client.post(
        path,
        files={"file": ("a.txt", data, "text/plain")},
        headers=headers,
        **kwargs,
    )


def _wait_terminal(client: TestClient, job_id: str, key: str = KEY_A) -> dict:
    """轮询到终态。轮询期间恒 200，业务成败只看 body。"""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        response = client.get(f"/v1/jobs/{job_id}", headers={"X-Pumice-Api-Key": key})
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] in {"succeeded", "failed", "canceled"}:
            return payload
        time.sleep(0.05)
    raise AssertionError(f"任务 {job_id} 30s 内未到终态")


def test_missing_credentials_returns_401(client):
    response = client.post(
        "/v1/parse", files={"file": ("a.txt", TXT, "text/plain")}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "missing_credentials"
    assert response.json()["error"]["requestId"]


def test_invalid_api_key_returns_401(client):
    response = _post(client, "/v1/parse", key="wrong-key")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


def test_both_credentials_returns_400(client):
    response = client.post(
        "/v1/parse",
        files={"file": ("a.txt", TXT, "text/plain")},
        headers={"X-Pumice-Api-Key": KEY_A, "Authorization": "Bearer whatever"},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "ambiguous_credentials"


def test_sync_parse_returns_result_envelope(client):
    response = _post(client, "/v1/parse")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "succeeded"
    assert payload["requestId"]
    assert payload["result"]["schema_version"] == SCHEMA_VERSION
    assert [block["text"] for block in payload["result"]["content"]] == ["hello", "world"]


def test_async_job_returns_202_then_succeeds(client):
    response = _post(client, "/v1/jobs")

    assert response.status_code == 202
    job_id = response.json()["jobId"]
    assert response.headers["Operation-Location"] == f"/v1/jobs/{job_id}"
    assert response.headers["Retry-After"] == "1"

    payload = _wait_terminal(client, job_id)
    assert payload["status"] == "succeeded"
    assert payload["result"]["schema_version"] == SCHEMA_VERSION


def test_idempotency_key_returns_same_job(client):
    headers = {"Idempotency-Key": "abc-123"}

    first = _post(client, "/v1/jobs", headers=headers)
    second = _post(client, "/v1/jobs", headers=headers)

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["jobId"] == second.json()["jobId"]


def test_idempotency_conflict_returns_409(client):
    headers = {"Idempotency-Key": "abc-123"}
    _post(client, "/v1/jobs", headers=headers)

    conflict = _post(client, "/v1/jobs", data=b"different\n", headers=headers)

    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"


def test_cross_tenant_job_read_returns_404(client):
    job_id = _post(client, "/v1/jobs").json()["jobId"]

    peek = client.get(f"/v1/jobs/{job_id}", headers={"X-Pumice-Api-Key": KEY_B})

    assert peek.status_code == 404
    assert peek.json()["error"]["code"] == "job_not_found"


def test_queue_saturated_returns_429(client_factory):
    with client_factory(queue_max_depth=0) as client:
        response = _post(client, "/v1/jobs")

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "queue_saturated"


def test_tenant_quota_exceeded_returns_429(client):
    response = _post(client, "/v1/jobs", key=KEY_B)

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "tenant_quota_exceeded"


def test_unsupported_format_returns_415(client):
    response = client.post(
        "/v1/parse",
        files={"file": ("a.bin", b"\x00\x01", "application/octet-stream")},
        headers={"X-Pumice-Api-Key": KEY_A},
    )

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported"


def test_empty_content_returns_422(client):
    response = _post(client, "/v1/parse", data=b"   \n")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "empty"


def test_engine_exception_text_never_reaches_client(client):
    """引擎原始异常文本不进响应体：里面可能有内部路径或文档片段。"""
    response = _post(client, "/v1/parse", data=b"\xff\xfe\x00broken")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "corrupt"
    assert response.json()["error"]["message"] == "文档已损坏，无法解析"
    assert "UnicodeDecodeError" not in response.text


def test_invalid_json_body_does_not_echo_input(client):
    """校验错误不回显输入值——那可能是文件内容本身。"""
    response = client.post(
        "/v1/parse",
        json={"fileName": "a.txt", "contentBase64": 12345},
        headers={"X-Pumice-Api-Key": KEY_A},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert "12345" not in response.text


def test_json_body_matches_multipart(client):
    form = _post(client, "/v1/parse")

    body = client.post(
        "/v1/parse",
        json={
            "fileName": "a.txt",
            "contentBase64": base64.b64encode(TXT).decode(),
        },
        headers={"X-Pumice-Api-Key": KEY_A},
    )

    assert body.status_code == 200
    assert body.json()["result"] == form.json()["result"]


def test_cancel_marks_job_canceled(client_factory):
    with client_factory(embedded_worker=False) as client:
        job_id = _post(client, "/v1/jobs").json()["jobId"]

        canceled = client.delete(
            f"/v1/jobs/{job_id}", headers={"X-Pumice-Api-Key": KEY_A}
        )

    assert canceled.status_code == 200
    assert canceled.json()["status"] == "canceled"


def test_job_list_is_tenant_scoped_and_cursor_paged(client_factory):
    with client_factory(embedded_worker=False) as client:
        for _ in range(3):
            _post(client, "/v1/jobs")

        first = client.get("/v1/jobs?limit=2", headers={"X-Pumice-Api-Key": KEY_A})
        assert first.status_code == 200
        assert len(first.json()["items"]) == 2
        assert first.json()["nextCursor"]

        second = client.get(
            f"/v1/jobs?limit=2&cursor={first.json()['nextCursor']}",
            headers={"X-Pumice-Api-Key": KEY_A},
        )
        assert second.json()["items"][0]["jobId"] != first.json()["items"][0]["jobId"]

        other = client.get("/v1/jobs", headers={"X-Pumice-Api-Key": KEY_B})
        assert other.json()["items"] == []


def test_oversized_result_is_externalized(client_factory):
    with client_factory(result_inline_max_bytes=64) as client:
        response = _post(client, "/v1/parse")
        assert response.status_code == 202
        job_id = response.json()["jobId"]
        assert response.headers["Operation-Location"] == f"/v1/jobs/{job_id}"

        payload = _wait_terminal(client, job_id)
        assert payload["status"] == "succeeded"
        assert payload["result"]["location"] == f"/v1/jobs/{job_id}/result"

        fetched = client.get(
            f"/v1/jobs/{job_id}/result", headers={"X-Pumice-Api-Key": KEY_A}
        )
        assert fetched.status_code == 200
        assert fetched.json()["result"]["schema_version"] == SCHEMA_VERSION


def test_locate_sentence_endpoint_does_not_exist(client):
    """ADR-011 验收 11：句级定位守卫。

    `/locate-sentence` 首发不提供（无消费者），没有它的测试反而容易
    被顺手加回来。解除条件满足后先改 ADR-011 再改实现。
    """
    headers = {"X-Pumice-Api-Key": KEY_A}
    response = client.post(
        "/v1/locate-sentence", headers=headers, content=b'{"sentence": "x"}'
    )
    assert response.status_code == 404, response.text
