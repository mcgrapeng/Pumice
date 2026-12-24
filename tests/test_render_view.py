"""渲染视图端点与解析选项传递。

Office 文档没有固定页面——pdf.js 打不开 docx/xlsx/pptx，坐标就没有对照
物。服务端把原文渲染成 PDF（`GET /v1/jobs/{id}/render`），前端照常用
pdf.js 渲染它，渲染定位算出的 bbox 就与页面一一对应了。

`options` 是调用方传给插件的解析选项（如 `renderLocate=true`），必须从
上传表单/JSON 一路走到 Task、队列与内核。
"""

from __future__ import annotations

import io
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

KEY_A = "key-a"
KEY_B = "key-b"


def _docx_bytes() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("Render View Check", level=1)
    document.add_paragraph("Body paragraph that must be locatable in the rendered output.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _soffice_runs() -> bool:
    """soffice 不只是存在——还得真能跑起来。

    `find_binary` 只查二进制在不在。沙箱里二进制在、但它依赖的 dylib 被
    file-system sandbox 挡住（`dyld: Library not loaded: libuno_sal.dylib.3
    … file system sandbox blocked open()`）——只查存在性会让 4 条测试
    在沙箱里假失败。跑一次 `--version` 确认可用。
    """
    import subprocess

    from pumice.plugins.registry import find_binary

    binary = find_binary("soffice")
    if binary is None:
        return False
    try:
        proc = subprocess.run(
            [binary, "--version"], capture_output=True, timeout=60, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


needs_soffice = pytest.mark.skipif(
    not _soffice_runs(), reason="soffice 不存在或跑不起来（缺依赖/沙箱挡住）"
)


def _post(
    client: TestClient,
    name: str = "a.txt",
    data: bytes = b"hello\nworld\n",
    *,
    key: str = KEY_A,
    retain: bool | None = None,
    form: dict[str, str] | None = None,
):
    headers = {"X-Pumice-Api-Key": key}
    files = {"file": (name, data, "application/octet-stream")}
    payload = dict(form or {})
    if retain is not None:
        payload["retainSource"] = "true" if retain else "false"
    return client.post("/v1/jobs", files=files, headers=headers, data=payload)


def _wait_terminal(client: TestClient, job_id: str, key: str = KEY_A) -> dict:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        payload = client.get(
            f"/v1/jobs/{job_id}", headers={"X-Pumice-Api-Key": key}
        ).json()
        if payload["status"] in {"succeeded", "failed", "canceled"}:
            return payload
        time.sleep(0.05)
    raise AssertionError(f"任务 {job_id} 60s 内未到终态")


def test_render_not_retained_when_source_not_requested(client: TestClient):
    response = _post(client)
    assert response.status_code == 202
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    render = client.get(
        f"/v1/jobs/{job_id}/render", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert render.status_code == 404
    assert render.json()["error"]["code"] == "render_not_retained"


def test_render_unavailable_for_non_renderable_format(client: TestClient):
    """保留原文但格式本身不需要渲染（txt）→ 410，与「未请求保留」区分。"""
    response = _post(client, retain=True)
    assert response.status_code == 202
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    render = client.get(
        f"/v1/jobs/{job_id}/render", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert render.status_code == 410
    assert render.json()["error"]["code"] == "render_unavailable"


def test_render_view_requires_credentials(client: TestClient):
    response = _post(client, retain=True)
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    assert client.get(f"/v1/jobs/{job_id}/render").status_code == 401


def test_render_is_not_visible_across_tenants(client: TestClient):
    response = _post(client, retain=True)
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    render = client.get(
        f"/v1/jobs/{job_id}/render", headers={"X-Pumice-Api-Key": KEY_B}
    )
    assert render.status_code == 404
    assert render.json()["error"]["code"] == "job_not_found"


@needs_soffice
def test_render_view_is_available_immediately_after_succeeded(client: TestClient):
    """竞态回归：`succeeded` 一出现，原文与渲染视图就必须可读。

    保留动作（含 soffice 渲染，要好几秒）必须在状态翻成 succeeded **之前**
    完成——否则客户端一看到 succeeded 就去取，会撞上 404/410 的窗口。
    """
    response = _post(client, name="a.docx", data=_docx_bytes(), retain=True)
    assert response.status_code == 202
    job_id = response.json()["jobId"]
    state = _wait_terminal(client, job_id)
    assert state["status"] == "succeeded"

    # 不 sleep、不重试：succeeded 之后必须马上能取到。
    source = client.get(
        f"/v1/jobs/{job_id}/source", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert source.status_code == 200

    render = client.get(
        f"/v1/jobs/{job_id}/render", headers={"X-Pumice-Api-Key": KEY_A}
    )
    assert render.status_code == 200
    assert render.headers["content-type"] == "application/pdf"
    assert render.headers["x-content-type-options"] == "nosniff"
    assert render.content.startswith(b"%PDF")


def test_multipart_options_land_on_the_task(client: TestClient, tmp_path):
    """表单的 `options[键]=值` 要一路进 Task（客户传 renderLocate=true 的路径）。"""
    response = _post(client, form={"options[renderLocate]": "true"})
    assert response.status_code == 202
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    db = tmp_path / "data" / "pumice.db"
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT options FROM tasks WHERE task_id = ?", (job_id,)
        ).fetchone()
    assert row is not None
    assert '"renderLocate"' in row[0]
    assert '"true"' in row[0]


def test_json_options_land_on_the_task(client: TestClient, tmp_path):
    import base64
    import json

    payload = {
        "fileName": "a.txt",
        "contentBase64": base64.b64encode(b"hello").decode("ascii"),
        "options": {"renderLocate": True},
    }
    response = client.post(
        "/v1/jobs",
        headers={"X-Pumice-Api-Key": KEY_A},
        json=payload,
    )
    assert response.status_code == 202
    job_id = response.json()["jobId"]
    _wait_terminal(client, job_id)

    db = tmp_path / "data" / "pumice.db"
    with sqlite3.connect(db) as conn:
        row = conn.execute(
            "SELECT options FROM tasks WHERE task_id = ?", (job_id,)
        ).fetchone()
    assert row is not None
    stored = json.loads(row[0])
    assert stored == {"renderLocate": True}
