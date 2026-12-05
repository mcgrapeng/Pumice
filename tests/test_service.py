"""接入层测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from pumice.service.app import app

client = TestClient(app)


def test_parse_txt_endpoint():
    response = client.post(
        "/v1/parse", files={"file": ("a.txt", b"hello\nworld\n", "text/plain")}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == "1.0.0"
    assert [block["text"] for block in payload["content"]] == ["hello", "world"]


def test_unsupported_format_returns_415():
    response = client.post(
        "/v1/parse", files={"file": ("a.bin", b"\x00\x01", "application/octet-stream")}
    )

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported"


def test_empty_content_returns_422():
    response = client.post(
        "/v1/parse", files={"file": ("a.txt", b"   \n", "text/plain")}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "empty"
