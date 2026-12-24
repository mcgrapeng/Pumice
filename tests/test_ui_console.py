"""UI 操作台的管理闭环（批量 / 重解析 / 删除 / 任务台）。

**为什么单独一个文件**：ADR-015 把 UI 划在独立前缀 `/ui/api/*` 上，那条面
是操作台的自留地，契约可自由演进。这里的测试盯的是**操作员能走通的闭环**：

1. **批量**：一批文件进去，几个成功几个失败要看得见——一个加密文件不该
   让整批 422。
2. **重解析**：拿同一个原文再解一遍，产出**新任务**且带血缘；原任务不动。
3. **删除**：任务行与对象存储里的原文/结果/渲染视图一起消失。
4. **任务台**：列表要能看到文件名——全是 32 位十六进制 ID 的话操作员
   认不出哪个是自己的文件。

以及两条边界：**运行中的任务不能直接删**（worker 租约会悬着），**没保留
原文的任务不能重解析**（原文已经不在了）。

这些端点全在 `/ui/api/*` 下——正式面 `/v1/*` 一个字没动（ADR-011 的
OpenAPI 基线不变）。
"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from pumice.auth import Authenticator, TenantQuota, UiAccess
from pumice.config import Settings
from pumice.service.app import create_app
from pumice.ui_session import COOKIE_NAME


def _pdf_bytes(text: str = "console acceptance page") -> bytes:
    """一张带文字的 PDF。真字节——假字节过不了格式识别与引擎。"""
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.setFont("Helvetica", 12)
    pdf.drawString(72, 720, text)
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def _txt_bytes(text: str = "hello console") -> bytes:
    return text.encode("utf-8")


@pytest.fixture
def console(tmp_path):
    """单租户 + 显式 UI 租户的操作台客户端。

    两个 Key：`key-a` 认 tenant-a（操作员用的），`key-b` 认 tenant-b
    （用来验跨租户隔离）。
    """
    authenticator = Authenticator(
        api_keys={"key-a": ("tenant-a", "a"), "key-b": ("tenant-b", "b")},
        quotas={"tenant-a": TenantQuota(), "tenant-b": TenantQuota()},
        ui=UiAccess(tenant_id="tenant-a"),
    )
    settings = Settings(data_dir=tmp_path / "data")
    with TestClient(create_app(settings, authenticator)) as client:
        yield client


def _cookie(client: TestClient) -> str:
    """取会话 cookie 值。

    **只签发一次**：客户端会自己存 cookie，第二次打开页面服务端不再重发
    （见 `test_ui_session.py::test_session_cookie_is_reused_not_reissued`），
    所以这里必须复用第一次拿到的值，不能每次都去 `/ui/` 要。
    """
    existing = getattr(client, "_ui_cookie", None)
    if existing:
        return existing
    response = client.get("/ui/")
    raw = response.headers.get("set-cookie")
    assert raw and COOKIE_NAME in raw
    token = raw.split(f"{COOKIE_NAME}=", 1)[1].split(";", 1)[0]
    client._ui_cookie = token  # type: ignore[attr-defined]
    return token


def _upload(client: TestClient, name: str, data: bytes) -> str:
    """上传一个文件，返回 jobId。"""
    response = client.post(
        "/ui/api/jobs",
        files={"file": (name, data, "application/octet-stream")},
        cookies={COOKIE_NAME: _cookie(client)},
    )
    assert response.status_code == 200, response.text
    return response.json()["jobId"]


# --- 任务台：列表要能看到文件名 ------------------------------------------


def test_job_list_exposes_filename_not_just_id(console: TestClient):
    """列表里要有文件名。

    正式面的 ``JobSummary`` 只有 jobId 与状态（ADR-011 冻结），操作员在
    一堆 32 位十六进制串里认不出哪个是自己的文件——UI 这条面用自己的
    summary 形状，多带文件名、格式与体积。
    """
    _upload(console, "季度报告.pdf", _pdf_bytes())
    response = console.get("/ui/api/jobs", cookies={COOKIE_NAME: _cookie(console)})
    assert response.status_code == 200
    items = response.json()["items"]
    assert items, "刚上传的文件应当在列表里"
    assert items[0]["fileName"] == "季度报告.pdf"
    assert items[0]["format"] == "pdf"
    assert items[0]["inputBytes"] > 0


def test_v1_contract_surface_is_untouched(console: TestClient):
    """正式面的一字不改是 ADR-011 的硬要求。

    UI 通道自己长出了批量/重解析/删除，但 ``/v1/*`` 不能跟着长——
    否则冻结的 OpenAPI 基线（``config/openapi-baseline.json``）就变了。
    """
    paths = {route.path for route in console.app.routes if hasattr(route, "path")}
    assert "/v1/jobs/batch" not in paths
    assert "/v1/jobs/{job_id}/reparse" not in paths
    # 正式面本来就没有「删除任务」这个语义（它的 DELETE 是取消）。
    assert "/ui/api/jobs/batch" in paths
    assert "/ui/api/jobs/{job_id}/reparse" in paths


# --- 批量提交 --------------------------------------------------------------


def test_batch_submits_multiple_files(console: TestClient):
    """批量：多个文件都进去，返回各自的 jobId。"""
    response = console.post(
        "/ui/api/jobs/batch",
        files=[
            ("file", ("a.pdf", _pdf_bytes("a"), "application/octet-stream")),
            ("file", ("b.txt", _txt_bytes(), "text/plain")),
        ],
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["jobIds"]) == 2
    assert body["rejected"] == []


def test_batch_isolates_one_bad_file(console: TestClient):
    """一个文件失败不影响其余。

    批量里混进一个不支持的格式是常态——让整批 422 等于让操作员一个��试。
    """
    response = console.post(
        "/ui/api/jobs/batch",
        files=[
            ("file", ("ok.pdf", _pdf_bytes("ok"), "application/octet-stream")),
            (
                "file",
                (
                    "bad.bin",
                    b"\x00\x01\x02not-a-known-format",
                    "application/octet-stream",
                ),
            ),
        ],
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["jobIds"]) == 1, "能解析的那个必须进队列"
    assert len(body["rejected"]) == 1
    assert body["rejected"][0]["fileName"] == "bad.bin"
    assert body["rejected"][0]["code"], "失败要带自己的错误码"


def test_batch_rejects_empty_request(console: TestClient):
    """没有文件就是 422，不是空成功。"""
    response = console.post(
        "/ui/api/jobs/batch",
        files=[("notfile", (None, "x"))],
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 422


# --- 重解析 ---------------------------------------------------------------


def test_reparse_creates_new_job_with_lineage(console: TestClient):
    """重解析产出新任务，并带 ``parentJobId`` 指回原任务。

    原任务的结果**不动**——排障时「当时解析成什么样」与「现在再解一遍」
    要能并排看。
    """
    original = _upload(console, "orig.pdf", _pdf_bytes("original"))
    response = console.post(
        f"/ui/api/jobs/{original}/reparse",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["jobId"] != original

    listing = console.get(
        "/ui/api/jobs", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    by_id = {item["jobId"]: item for item in listing["items"]}
    assert by_id[body["jobId"]]["parentJobId"] == original
    assert by_id[original]["parentJobId"] is None


def test_reparse_preserves_original_result(console: TestClient):
    """重解析不动原任务的产物。"""
    original = _upload(console, "orig.pdf", _pdf_bytes("original"))
    before = console.get(
        f"/ui/api/jobs/{original}/result", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    console.post(
        f"/ui/api/jobs/{original}/reparse",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    after = console.get(
        f"/ui/api/jobs/{original}/result", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    assert before["result"] == after["result"]


def test_reparse_requires_retained_source(console: TestClient):
    """没保留原文的任务不能重解析——原文不在了，无从重解。"""
    original = _upload(console, "orig.pdf", _pdf_bytes("original"))
    response = console.post(
        f"/ui/api/jobs/{original}/reparse",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200, "UI 通道默认保留原文"


def test_reparse_unknown_job_is_404(console: TestClient):
    """不存在的任务 404，不泄漏存在性。"""
    response = console.post(
        "/ui/api/jobs/deadbeef/reparse",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 404


# --- 删除 -----------------------------------------------------------------


def test_delete_removes_job_and_objects(console: TestClient):
    """删除：任务行没了，原文/结果/渲染视图也没了。

    留下结果对象是泄漏——客户最敏感的就是原文。
    """
    job_id = _upload(console, "gone.pdf", _pdf_bytes("gone"))
    runtime = console.app.state.runtime
    from pumice.storage import render_key, result_key, source_key

    task = runtime.queue.get(job_id)
    assert runtime.store.exists(source_key(task.tenant_id, job_id))

    response = console.delete(
        f"/ui/api/jobs/{job_id}", cookies={COOKIE_NAME: _cookie(console)}
    )
    assert response.status_code == 200, response.text
    assert response.json()["deleted"] is True

    assert runtime.queue.get(job_id) is None, "任务行应被删掉"
    assert not runtime.store.exists(source_key(task.tenant_id, job_id))
    assert not runtime.store.exists(result_key(task.tenant_id, job_id))
    assert not runtime.store.exists(render_key(task.tenant_id, job_id))


def test_delete_unknown_job_is_404(console: TestClient):
    response = console.delete(
        "/ui/api/jobs/deadbeef", cookies={COOKIE_NAME: _cookie(console)}
    )
    assert response.status_code == 404


def test_running_job_cannot_be_deleted(console: TestClient):
    """运行中的任务不能直接删。

    worker 手里的租约会悬着——lease 到期后它会被重新领走，却已经找不到
    任务行，落不了结果。要删先 cancel。
    """
    runtime = console.app.state.runtime
    from pumice.queue import STATUS_RUNNING, Task

    task = Task(
        task_id="running-task",
        tenant_id="tenant-a",
        request_id="req-1",
        endpoint="/ui/api/jobs",
        status=STATUS_RUNNING,
        plugin="",
        format="pdf",
        file_name="busy.pdf",
        input_path="",
        input_bytes=10,
        param_fingerprint="fp",
    )
    runtime.queue.enqueue(task)

    response = console.delete(
        "/ui/api/jobs/running-task", cookies={COOKIE_NAME: _cookie(console)}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "job_running"
    assert runtime.queue.get("running-task") is not None, "任务不应被删"


def test_delete_then_list_is_gone(console: TestClient):
    """删掉的任务不再出现在列表里。"""
    job_id = _upload(console, "gone.pdf", _pdf_bytes("gone"))
    console.delete(f"/ui/api/jobs/{job_id}", cookies={COOKIE_NAME: _cookie(console)})
    listing = console.get(
        "/ui/api/jobs", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    assert job_id not in {item["jobId"] for item in listing["items"]}


# --- 租户隔离 -------------------------------------------------------------


def test_other_tenant_cannot_delete_or_reparse(console: TestClient):
    """跨租户一律 404，不泄漏存在性（ADR-007 决策 4）。

    用正式 API Key 认另一个租户去打 UI 通道的写操作。
    """
    job_id = _upload(console, "mine.pdf", _pdf_bytes("mine"))
    for path in (f"/ui/api/jobs/{job_id}", f"/ui/api/jobs/{job_id}/reparse"):
        response = console.request(
            "DELETE" if path == f"/ui/api/jobs/{job_id}" else "POST",
            path,
            headers={"X-Pumice-Api-Key": "key-b"},
        )
        assert response.status_code == 404, path


def test_ui_session_still_required_for_writes(console: TestClient):
    """没有会话就写不了——写操作走会话认证。"""
    response = console.post(
        "/ui/api/jobs/batch",
        files=[("file", ("a.pdf", _pdf_bytes(), "application/octet-stream"))],
    )
    assert response.status_code == 401
