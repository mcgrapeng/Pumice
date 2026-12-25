"""UI 操作台的管理面（引擎清单 / 取消 / 批量 / 血缘 / 导出 / 统计 / 筛选）。

**为什么单独一个文件**：`test_ui_console.py` 盯的是「解析回路的闭环」
（批量提交 / 重解析 / 删除 / 任务台）。这个文件盯**文件管理面**——把一个
解析服务的日常管理动作走通：

1. **取消**：运行中的任务先取消再删除（此前 UI 通道没有 cancel，死锁）。
2. **筛选 + 倒序**：文件库按状态/格式/关键词筛，最新在前（此前默认升序，
   首屏拿到的其实是最早的 50 条）。
3. **批量删除 / 批量重解析**：逐条成败，一个运行中的任务不该让整批失败。
4. **血缘**：重解析产物的父子关系整棵树。
5. **导出**：md / json / html 派生。
6. **统计**：页头计数。
7. **引擎清单**：哪些格式、有哪些引擎、哪个会被用、被拒的为什么。

全部在 `/ui/api/*` 下——正式面 `/v1/*` 一个字没动（ADR-011 基线不变）。
"""

from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient

from pumice.auth import Authenticator, TenantQuota, UiAccess
from pumice.config import Settings
from pumice.service.app import create_app
from pumice.ui_session import COOKIE_NAME


def _pdf_bytes(text: str = "manage acceptance page") -> bytes:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.setFont("Helvetica", 12)
    pdf.drawString(72, 720, text)
    pdf.showPage()
    pdf.save()
    return buf.getvalue()


@pytest.fixture
def console(tmp_path):
    authenticator = Authenticator(
        api_keys={"key-a": ("tenant-a", "a"), "key-b": ("tenant-b", "b")},
        quotas={"tenant-a": TenantQuota(), "tenant-b": TenantQuota()},
        ui=UiAccess(tenant_id="tenant-a"),
    )
    settings = Settings(data_dir=tmp_path / "data")
    with TestClient(create_app(settings, authenticator)) as client:
        yield client


def _cookie(client: TestClient) -> str:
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
    response = client.post(
        "/ui/api/jobs",
        files={"file": (name, data, "application/octet-stream")},
        cookies={COOKIE_NAME: _cookie(client)},
    )
    assert response.status_code == 200, response.text
    return response.json()["jobId"]


# --- 引擎清单 -------------------------------------------------------------


def test_engines_lists_formats_with_engines_and_rejected_reasons(console: TestClient):
    """引擎清单要能告诉操作员：有哪些引擎、哪个会被用、被拒的为什么。

    以前只有 `/v1/ready`（无类型、每次起子进程）——前端从没调过它，所以
    界面上看不到「这个格式有哪些引擎可选」。
    """
    response = console.get("/ui/api/engines", cookies={COOKIE_NAME: _cookie(console)})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert "formats" in payload and "rejectedPlugins" in payload

    pdf = payload["formats"]["pdf"]
    assert pdf["ready"] is True
    assert pdf["engines"], "PDF 必须至少有一个可用引擎"
    assert pdf["defaultEngine"] == pdf["engines"][0]
    assert pdf["tiers"], "逐档明细要给出"
    # 首档里 MinerU 排在第一位（没配服务时 rejectedReason 要写清楚）
    first = pdf["tiers"][0]
    names = [item["name"] for item in first["plugins"]]
    assert names[0] == "mineru", "MinerU 是 PDF 首档的首选"
    mineru = first["plugins"][0]
    assert mineru["available"] is False
    assert mineru["rejectedReason"], "被拒的插件要给出原因"


def test_ready_and_engines_share_one_verdict(console: TestClient):
    """`/v1/ready` 与 `/ui/api/engines` 的口径必须一致。

    此前 `/v1/ready` 在子进程里重写了一遍遍历逻辑，只看「有没有可用引擎」
    不看转换器档 → `doc` 在没装 soffice 的机器上探针报 ready、上传却被
    415 拒。两处必须是同一份实现（`registry.describe_engines`）。
    """
    ready = console.get("/v1/ready").json()
    engines = console.get(
        "/ui/api/engines", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    for format_id, item in ready["formats"].items():
        assert item["ready"] == engines["formats"][format_id]["ready"], format_id


def test_ready_and_engines_expose_same_capability_metadata(console: TestClient):
    """能力字段（ADR-016）在两个出口必须逐项一致。"""
    ready = console.get("/v1/ready").json()
    engines = console.get(
        "/ui/api/engines", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    for format_id, item in ready["formats"].items():
        other = engines["formats"][format_id]
        for left, right in zip(item["tiers"], other["tiers"]):
            for a, b in zip(left["plugins"], right["plugins"]):
                for key in ("capabilities", "costClass", "pageSelect", "protocol"):
                    assert a[key] == b[key], f"{format_id}:{a['name']}:{key}"


# --- 取消 -----------------------------------------------------------------


def test_cancel_marks_running_job_canceled(console: TestClient):
    """取消：排队/运行中的任务落 canceled 终态。

    这是「死锁」的另一半——`DELETE` 只接受终态任务（运行中返回 409
    `job_running`「请先取消再删除」），而 UI 通道此前根本没有 cancel。
    """
    runtime = console.app.state.runtime
    from pumice.queue import STATUS_NOT_STARTED, Task

    task = Task(
        task_id="queued-task",
        tenant_id="tenant-a",
        request_id="req-1",
        endpoint="/ui/api/jobs",
        status=STATUS_NOT_STARTED,
        plugin="",
        format="pdf",
        file_name="queued.pdf",
        input_path="",
        input_bytes=10,
        param_fingerprint="fp",
    )
    runtime.queue.enqueue(task)

    response = console.post(
        "/ui/api/jobs/queued-task/cancel", cookies={COOKIE_NAME: _cookie(console)}
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "canceled"
    assert runtime.queue.get("queued-task").status == "canceled"

    # 取消之后就能删了——死锁解开
    deleted = console.delete(
        "/ui/api/jobs/queued-task", cookies={COOKIE_NAME: _cookie(console)}
    )
    assert deleted.status_code == 200


def test_cancel_terminal_job_is_409(console: TestClient):
    """已结束的任务不能取消——它不是「排队中/运行中」，报 409 而不是静默成功。"""
    job_id = _upload(console, "done.pdf", _pdf_bytes())
    response = console.post(
        f"/ui/api/jobs/{job_id}/cancel", cookies={COOKIE_NAME: _cookie(console)}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "job_already_terminal"


def test_cancel_unknown_job_is_404(console: TestClient):
    response = console.post(
        "/ui/api/jobs/deadbeef/cancel", cookies={COOKIE_NAME: _cookie(console)}
    )
    assert response.status_code == 404


# --- 筛选与倒序 -----------------------------------------------------------


def test_files_list_is_newest_first(console: TestClient):
    """文件库默认倒序：最新上传的在最前面。

    此前 `list_tasks` 固定 `ORDER BY created_at` 升序，`fetchJobs(50)` 拿到
    的其实是最早的 50 条——刚上传的文件可能不在列表里。
    """
    first = _upload(console, "old.pdf", _pdf_bytes("old"))
    second = _upload(console, "new.pdf", _pdf_bytes("new"))
    payload = console.get(
        "/ui/api/files", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    ids = [item["jobId"] for item in payload["items"]]
    assert ids.index(second) < ids.index(first), "新的应排在前面"


def test_files_list_filters_by_status_format_and_query(console: TestClient):
    """按状态 / 格式 / 关键词筛。"""
    pdf_id = _upload(console, "report.pdf", _pdf_bytes("r"))
    _upload(console, "notes.txt", b"hello notes")

    by_format = console.get(
        "/ui/api/files?format=txt", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    assert len(by_format["items"]) == 1
    assert by_format["items"][0]["format"] == "txt"

    by_query = console.get(
        "/ui/api/files?q=report", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    assert [item["jobId"] for item in by_query["items"]] == [pdf_id]

    by_status = console.get(
        "/ui/api/files?status=failed", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    assert by_status["items"] == []


def test_files_list_carries_header_stats(console: TestClient):
    """列表自带页头统计，前端不用发第二次请求。"""
    _upload(console, "one.pdf", _pdf_bytes("1"))
    payload = console.get(
        "/ui/api/files", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    stats = payload["stats"]
    assert stats["total"] == 1
    assert stats["byStatus"]["succeeded"] == 1
    assert stats["byFormat"]["pdf"] == 1
    assert stats["totalBytes"] > 0


def test_stats_endpoint_is_independent(console: TestClient):
    """独立的统计端点。**不能挂在 `/jobs/stats`**——会被 `/jobs/{job_id}` 吃掉（404）。"""
    _upload(console, "x.pdf", _pdf_bytes("x"))
    payload = console.get(
        "/ui/api/stats", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    assert payload["total"] == 1


# --- 批量删除 / 批量重解析 ------------------------------------------------


def test_batch_delete_reports_per_job_outcome(console: TestClient):
    """批量删除：能删的删掉，运行中的跳过并给出理由，不存在的不泄漏存在性。"""
    job_id = _upload(console, "gone.pdf", _pdf_bytes("gone"))
    runtime = console.app.state.runtime
    from pumice.queue import STATUS_RUNNING, Task

    runtime.queue.enqueue(
        Task(
            task_id="busy",
            tenant_id="tenant-a",
            request_id="r",
            endpoint="/ui/api/jobs",
            status=STATUS_RUNNING,
            plugin="",
            format="pdf",
            file_name="busy.pdf",
            input_path="",
            input_bytes=1,
            param_fingerprint="fp",
        )
    )

    response = console.post(
        "/ui/api/jobs/batch-delete",
        json={"jobIds": [job_id, "busy", "nope"]},
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted"] == [job_id]
    codes = {item["jobId"]: item["code"] for item in body["skipped"]}
    assert codes["busy"] == "job_running"
    assert codes["nope"] == "job_not_found"


def test_batch_reparse_creates_lineage_children(console: TestClient):
    """批量重解析：每个成功的新任务都带 `parentJobId` 指回原任务。"""
    a = _upload(console, "a.pdf", _pdf_bytes("a"))
    b = _upload(console, "b.pdf", _pdf_bytes("b"))
    response = console.post(
        "/ui/api/jobs/batch-reparse",
        json={"jobIds": [a, b]},
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["jobIds"]) == 2
    assert body["rejected"] == []

    listing = console.get(
        "/ui/api/files?limit=100", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    by_id = {item["jobId"]: item for item in listing["items"]}
    for child in body["jobIds"]:
        assert by_id[child]["parentJobId"] in (a, b)


def test_batch_reparse_accepts_an_engine_override(console: TestClient):
    """批量重解析可以指定引擎——「换个引擎整批再解一遍」。

    只有本地文本层可用时选它：新任务的解析还是成功的（此机没有 MinerU）。
    """
    job_id = _upload(console, "a.pdf", _pdf_bytes("a"))
    response = console.post(
        "/ui/api/jobs/batch-reparse?plugin=pdf-text",
        json={"jobIds": [job_id]},
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["jobIds"], body

    runtime = console.app.state.runtime
    child = runtime.queue.get(body["jobIds"][0])
    assert child.plugin == "pdf-text", "引擎锁定要记在任务上"


def test_reparse_of_an_unfinished_job_reads_the_source_from_the_task_dir(
    console: TestClient,
):
    """重解析一个**还没解析完**的任务不该报 410 `source_expired`。

    `retainSource` 的原文是 worker 在翻 `succeeded` 之前才落对象存储的
    （worker.py `_cleanup`）。一个还在排队/运行中的任务在对象存储里根本
    没有原文，但任务目录里就放着原件——只看对象存储会把「还没存」误报成
    「已过期被回收」。
    """
    import time as _time

    runtime = console.app.state.runtime
    from pumice.queue import STATUS_NOT_STARTED, Task

    task_id = "unfinished"
    task_dir = runtime.settings.work_dir / "tenant-a" / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    source = task_dir / "pending.pdf"
    source.write_bytes(_pdf_bytes("pending"))
    runtime.queue.enqueue(
        Task(
            task_id=task_id,
            tenant_id="tenant-a",
            request_id="req-1",
            endpoint="/ui/api/jobs",
            status=STATUS_NOT_STARTED,
            plugin="",
            format="pdf",
            file_name="pending.pdf",
            input_path=str(source),
            input_bytes=len(source.read_bytes()),
            param_fingerprint="fp",
            created_at=_time.time(),
            retain_source=True,
        )
    )

    response = console.post(
        f"/ui/api/jobs/{task_id}/reparse", cookies={COOKIE_NAME: _cookie(console)}
    )
    assert response.status_code == 200, response.text
    assert response.json()["jobId"] != task_id


def test_batch_ids_over_limit_are_rejected(console: TestClient):
    """超过上限直接 413，不默默截断。"""
    ids = [f"job-{i}" for i in range(60)]
    response = console.post(
        "/ui/api/jobs/batch-delete",
        json={"jobIds": ids},
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "too_many_jobs"


# --- 血缘 -----------------------------------------------------------------


def test_lineage_returns_the_whole_tree_from_the_root(console: TestClient):
    """血缘：从任意节点都能查到整棵树（根 + 所有后代 + depth）。"""
    root = _upload(console, "root.pdf", _pdf_bytes("root"))
    child = console.post(
        f"/ui/api/jobs/{root}/reparse", cookies={COOKIE_NAME: _cookie(console)}
    ).json()["jobId"]
    grandchild = console.post(
        f"/ui/api/jobs/{child}/reparse", cookies={COOKIE_NAME: _cookie(console)}
    ).json()["jobId"]

    for anchor in (root, child, grandchild):
        response = console.get(
            f"/ui/api/jobs/{anchor}/lineage", cookies={COOKIE_NAME: _cookie(console)}
        )
        assert response.status_code == 200, response.text
        tree = response.json()
        assert tree["root"]["jobId"] == root, "从任何节点查到的根都应是同一个"
        nodes = {node["jobId"]: node for node in tree["nodes"]}
        assert set(nodes) == {root, child, grandchild}
        assert nodes[root]["depth"] == 0
        assert nodes[child]["depth"] == 1
        assert nodes[grandchild]["depth"] == 2


def test_lineage_of_a_lone_job_is_itself(console: TestClient):
    job_id = _upload(console, "lone.pdf", _pdf_bytes("lone"))
    tree = console.get(
        f"/ui/api/jobs/{job_id}/lineage", cookies={COOKIE_NAME: _cookie(console)}
    ).json()
    assert tree["root"]["jobId"] == job_id
    assert len(tree["nodes"]) == 1


# --- 导出 -----------------------------------------------------------------


def test_export_markdown_derives_from_content(console: TestClient):
    """导出 markdown：文本出段落/标题，表格出原样 HTML。"""
    job_id = _upload(console, "doc.pdf", _pdf_bytes("exported text"))
    response = console.get(
        f"/ui/api/jobs/{job_id}/export?format=md",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200, response.text
    assert "text/markdown" in response.headers["content-type"]
    assert "exported text" in response.text
    assert response.text.startswith("# doc.pdf")


def test_export_html_and_json(console: TestClient):
    job_id = _upload(console, "doc.pdf", _pdf_bytes("html export"))
    html = console.get(
        f"/ui/api/jobs/{job_id}/export?format=html",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert html.status_code == 200
    assert "html export" in html.text
    assert html.text.lstrip().startswith("<!DOCTYPE html>")

    payload = console.get(
        f"/ui/api/jobs/{job_id}/export?format=json",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert payload.status_code == 200
    body = json.loads(payload.text)
    assert body["content"], "JSON 导出应是完整结果体"


def test_export_download_sets_disposition(console: TestClient):
    job_id = _upload(console, "季度报告.pdf", _pdf_bytes("dl"))
    response = console.get(
        f"/ui/api/jobs/{job_id}/export?format=md&download=1",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 200
    disposition = response.headers.get("content-disposition", "")
    assert disposition.startswith("attachment;")
    assert disposition.endswith('.md"')


def test_export_unknown_format_is_422(console: TestClient):
    job_id = _upload(console, "x.pdf", _pdf_bytes("x"))
    response = console.get(
        f"/ui/api/jobs/{job_id}/export?format=pdf",
        cookies={COOKIE_NAME: _cookie(console)},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_export"


def test_export_skips_header_footer_origins():
    """页眉/页脚/批注不是正文——导出时跳过。"""
    from pumice.service.ui_manage import render_markdown

    payload = {
        "content": [
            {"type": "text", "text": "页眉文字", "content_origin": "header"},
            {"type": "text", "text": "正文段落", "content_origin": "body"},
            {"type": "text", "text": "一级标题", "heading_level": 1},
            {"type": "table", "html": "<table><tr><td>x</td></tr></table>"},
        ]
    }
    md = render_markdown(payload, "a.pdf")
    assert "页眉文字" not in md
    assert "正文段落" in md
    assert "# 一级标题" in md
    assert "<table>" in md


# --- 租户隔离 -------------------------------------------------------------


def test_manage_endpoints_enforce_tenant_isolation(console: TestClient):
    """跨租户一律 404，不泄漏存在性（ADR-007 决策 4）。"""
    job_id = _upload(console, "mine.pdf", _pdf_bytes("mine"))
    for path in (
        f"/ui/api/jobs/{job_id}/lineage",
        f"/ui/api/jobs/{job_id}/export?format=md",
    ):
        response = console.get(path, headers={"X-Pumice-Api-Key": "key-b"})
        assert response.status_code == 404, path


def test_manage_endpoints_require_a_session(console: TestClient):
    """管理面同样要认证——没有会话就是 401。"""
    for path in ("/ui/api/engines", "/ui/api/stats", "/ui/api/files"):
        response = console.get(path)
        assert response.status_code == 401, path
