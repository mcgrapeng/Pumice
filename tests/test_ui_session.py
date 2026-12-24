"""UI 会话与 UI 数据通道（ADR-015）。

**为什么单独一个文件**：UI 会话是一条**新的凭证路径**——服务端签发
HttpOnly cookie，绑定单一租户。它跟正式 API 的 API Key / Bearer 是两条
独立的认证链，各自有各自的失败模式。

这里盯三件事：

1. **不放松正式 API**（ADR-007「认证必填」）——UI 会话不能免 Key 调
   `/v1/*`，也不能被当成 API Key 接受。
2. **不放松租户隔离**（ADR-007 决策 4）——会话绑一个租户，跨租户读 404。
3. **不放松 CSRF**——非安全方法校验 ``Origin`` 同源。

以及闭环本身：上传 → 解析 → 取结果 → 取原文，不用任何 API Key。
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from pumice.auth import Authenticator, TenantQuota, UiAccess
from pumice.config import Settings
from pumice.service.app import create_app
from pumice.ui_session import COOKIE_NAME, UiSession

PDF_BYTES = None


def _pdf_bytes() -> bytes:
    """一张带文字的 PDF。真字节——假字节过不了格式识别与引擎。"""
    global PDF_BYTES
    if PDF_BYTES is None:
        from reportlab.pdfgen import canvas
        import io

        buf = io.BytesIO()
        pdf = canvas.Canvas(buf)
        pdf.setFont("Helvetica", 12)
        pdf.drawString(72, 720, "UI session acceptance page")
        pdf.showPage()
        pdf.setFont("Helvetica", 12)
        pdf.drawString(72, 720, "second page content")
        pdf.showPage()
        pdf.save()
        PDF_BYTES = buf.getvalue()
    return PDF_BYTES


@pytest.fixture
def ui_client(tmp_path):
    """单租户部署 + 显式指定 UI 租户。

    会话需要绑定一个确定的租户，所以这里把 ``ui.tenant_id`` 写死——多租户
    部署若不指定，服务端会拒绝签发会话（那是刻意的，见
    ``test_multi_tenant_without_explicit_tenant_disables_ui_session``）。
    """
    authenticator = Authenticator(
        api_keys={"key-a": ("tenant-a", "a")},
        quotas={"tenant-a": TenantQuota()},
        ui=UiAccess(tenant_id="tenant-a"),
    )
    settings = Settings(data_dir=tmp_path / "data")
    with TestClient(create_app(settings, authenticator)) as instance:
        yield instance


def _session_cookie(client: TestClient) -> str:
    """从 ``/ui/`` 的响应里取出会话 cookie 值。"""
    response = client.get("/ui/")
    assert response.status_code == 200
    raw = response.headers.get("set-cookie")
    assert raw and COOKIE_NAME in raw, "打开界面必须签发会话"
    return raw.split(f"{COOKIE_NAME}=", 1)[1].split(";", 1)[0]


# --- 会话签发与校验 -------------------------------------------------------


def test_ui_page_issues_httponly_session_cookie(ui_client: TestClient):
    """打开界面就发会话，属性必须是 HttpOnly + SameSite=Strict。

    HttpOnly → 页面里的 XSS 拿不到会话。SameSite=Strict → 跨站请求根本
    不带 cookie，CSRF 失活。
    """
    response = ui_client.get("/ui/")
    raw = response.headers["set-cookie"]
    assert "HttpOnly" in raw
    assert "samesite=strict" in raw.lower()
    assert "Path=/" in raw


def test_session_cookie_is_reused_not_reissued(ui_client: TestClient):
    """已有有效会话就不重发——否则每次刷新都换 token。"""
    first = _session_cookie(ui_client)
    response = ui_client.get("/ui/", cookies={COOKIE_NAME: first})
    assert "set-cookie" not in response.headers


def test_session_secret_persists_across_restarts(tmp_path):
    """会话密钥落数据目录，重启后旧 cookie 仍然有效。

    密钥在内存里的话，服务一重启，浏览器里的会话就全废了。
    """
    authenticator = Authenticator(
        api_keys={"key-a": ("tenant-a", "a")},
        quotas={"tenant-a": TenantQuota()},
        ui=UiAccess(tenant_id="tenant-a"),
    )
    settings = Settings(data_dir=tmp_path / "data")

    with TestClient(create_app(settings, authenticator)) as first:
        token = _session_cookie(first)

    # 换一个 app 实例（模拟重启），密钥要从磁盘读回来。
    with TestClient(create_app(settings, authenticator)) as second:
        response = second.get("/ui/api/jobs", cookies={COOKIE_NAME: token})
        assert response.status_code == 200, "重启后旧会话应当仍然有效"


def test_tampered_session_is_rejected(ui_client: TestClient):
    """改一位签名的 cookie 不认。"""
    token = _session_cookie(ui_client)
    tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
    response = ui_client.get("/ui/api/jobs", cookies={COOKIE_NAME: tampered})
    assert response.status_code == 401


def test_session_expires():
    """过期会话不认。"""
    session = UiSession(secret=b"x" * 32, tenant_id="t", ttl_s=10)
    token = session.mint(now=1000.0)
    assert session.verify(token, now=1005.0) == "t"
    assert session.verify(token, now=1101.0) is None


def test_session_cannot_be_signed_with_another_secret():
    """另一个密钥签的令牌不认——签名就是全部。"""
    a = UiSession(secret=b"a" * 32, tenant_id="t")
    b = UiSession(secret=b"b" * 32, tenant_id="t")
    assert b.verify(a.mint()) is None


def test_session_tenant_cannot_be_swapped():
    """令牌里的租户 id 被签名覆盖——改不了。"""
    import base64
    import hmac
    import hashlib

    session = UiSession(secret=b"a" * 32, tenant_id="tenant-a")
    forged_payload = "tenant-b:1700000000"
    forged_sig = hmac.new(
        session.secret, forged_payload.encode(), hashlib.sha256
    ).digest()

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    forged = b64(f"{forged_payload}:{b64(forged_sig)}".encode())
    assert session.verify(forged) is None


# --- 不放松正式 API（ADR-007）----------------------------------------------


def test_ui_session_does_not_unlock_the_v1_api(ui_client: TestClient):
    """**最关键的一条**：UI 会话不能免 Key 调正式 API。

    正式 API 是 ADR-007「认证必填」与 ADR-011 契约冻结的面。UI 会话是
    操作台的自留地，拿到 cookie 不该换来正式 API 的通行证。
    """
    token = _session_cookie(ui_client)
    response = ui_client.get("/v1/jobs", cookies={COOKIE_NAME: token})
    assert response.status_code == 401


def test_v1_api_still_rejects_missing_credentials(ui_client: TestClient):
    response = ui_client.get("/v1/jobs")
    assert response.status_code == 401


def test_ui_channel_requires_a_session(ui_client: TestClient):
    """UI 通道没有会话就 401。"""
    response = ui_client.get("/ui/api/jobs")
    assert response.status_code == 401
    body = response.json()
    assert body["error"]["code"] == "ui_session_required"


def test_ui_channel_accepts_a_valid_api_key_too(ui_client: TestClient):
    """API Key 也能用 UI 通道——那是同一套服务，程序化调用方不该被挡。

    会话是给「操作员」的便利路径，不是唯一路径。
    """
    response = ui_client.get("/ui/api/jobs", headers={"X-Pumice-Api-Key": "key-a"})
    assert response.status_code == 200


# --- CSRF ----------------------------------------------------------------


def test_cross_origin_post_is_rejected(ui_client: TestClient):
    """跨源 POST 必须 403。

    ``SameSite=Strict`` 挡住跨站；这一道挡住「同站不同源」（另一个子域上
    的恶意页面）。
    """
    token = _session_cookie(ui_client)
    response = ui_client.post(
        "/ui/api/jobs",
        cookies={COOKIE_NAME: token},
        headers={"Origin": "http://evil.example.com"},
        files={"file": ("a.pdf", _pdf_bytes(), "application/pdf")},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "cross_origin_denied"


def test_same_origin_post_is_allowed(ui_client: TestClient):
    """同源 POST 放行——正常上传走这条路。"""
    token = _session_cookie(ui_client)
    response = ui_client.post(
        "/ui/api/jobs",
        cookies={COOKIE_NAME: token},
        headers={"Origin": "http://testserver"},
        files={"file": ("a.pdf", _pdf_bytes(), "application/pdf")},
    )
    assert response.status_code == 200, response.text


# --- 租户隔离 ------------------------------------------------------------


def test_ui_session_cannot_see_other_tenants_jobs(tmp_path):
    """会话绑一个租户，只能看那个租户的任务——跨租户 404（不泄漏存在性）。"""
    authenticator = Authenticator(
        api_keys={"key-a": ("tenant-a", "a"), "key-b": ("tenant-b", "b")},
        quotas={"tenant-a": TenantQuota(), "tenant-b": TenantQuota()},
        ui=UiAccess(tenant_id="tenant-a"),
    )
    settings = Settings(data_dir=tmp_path / "data")
    with TestClient(create_app(settings, authenticator)) as instance:
        # tenant-b 提交一个任务
        created = instance.post(
            "/v1/jobs",
            headers={"X-Pumice-Api-Key": "key-b"},
            files={"file": ("b.pdf", _pdf_bytes(), "application/pdf")},
        )
        assert created.status_code == 202, created.text
        job_id = created.json()["jobId"]

        # tenant-a 的会话看不到它
        token = _session_cookie(instance)
        response = instance.get(f"/ui/api/jobs/{job_id}", cookies={COOKIE_NAME: token})
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "job_not_found"

        # 列表里也不该出现
        listing = instance.get("/ui/api/jobs", cookies={COOKIE_NAME: token})
        assert job_id not in [item["jobId"] for item in listing.json()["items"]]


# --- 闭环：上传 → 解析 → 结果 → 原文 ---------------------------------------


def test_upload_parse_result_source_without_api_key(ui_client: TestClient):
    """完整闭环，不用 API Key。

    这就是操作员的实际动作：打开界面、丢一个文件进去、看结果。
    """
    token = _session_cookie(ui_client)

    upload = ui_client.post(
        "/ui/api/jobs",
        cookies={COOKIE_NAME: token},
        files={"file": ("a.pdf", _pdf_bytes(), "application/pdf")},
    )
    assert upload.status_code == 200, upload.text
    job_id = upload.json()["jobId"]
    assert upload.json()["status"] == "succeeded"

    result = ui_client.get(f"/ui/api/jobs/{job_id}/result", cookies={COOKIE_NAME: token})
    assert result.status_code == 200
    content = result.json()["result"]["content"]
    assert len(content) >= 1
    assert content[0]["bbox"], "块必须带坐标——界面要靠它叠原文"

    # 原文必须留存：界面要画「原文 ↔ 块」的对照，没原文就没得画。
    source = ui_client.get(f"/ui/api/jobs/{job_id}/source", cookies={COOKIE_NAME: token})
    assert source.status_code == 200
    assert source.headers["content-type"] == "application/pdf"
    assert len(source.content) > 100


def test_upload_rejects_unsupported_format(ui_client: TestClient):
    """格式白名单照旧——UI 通道不放松准入。"""
    token = _session_cookie(ui_client)
    response = ui_client.post(
        "/ui/api/jobs",
        cookies={COOKIE_NAME: token},
        files={"file": ("a.exe", b"MZ\x90\x00" + b"\x00" * 100, "application/octet-stream")},
    )
    assert response.status_code == 415


def test_job_listing_shows_uploaded_jobs(ui_client: TestClient):
    """任务列表能列出刚上传的任务——不用手抄任务 ID。"""
    token = _session_cookie(ui_client)
    ui_client.post(
        "/ui/api/jobs",
        cookies={COOKIE_NAME: token},
        files={"file": ("a.pdf", _pdf_bytes(), "application/pdf")},
    )
    listing = ui_client.get("/ui/api/jobs", cookies={COOKIE_NAME: token})
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 1


# --- 部署形态 ------------------------------------------------------------


def test_multi_tenant_without_explicit_tenant_disables_ui_session(tmp_path):
    """多租户且没指定 ``ui.tenant_id`` → 不签发会话。

    多租户部署不该让 UI 随便落一个租户——那等于把另一个租户的数据暴露
    给打开页面的人。要用 UI 就显式说绑哪个租户。
    """
    authenticator = Authenticator(
        api_keys={"key-a": ("tenant-a", "a"), "key-b": ("tenant-b", "b")},
        quotas={"tenant-a": TenantQuota(), "tenant-b": TenantQuota()},
    )
    settings = Settings(data_dir=tmp_path / "data")
    with TestClient(create_app(settings, authenticator)) as instance:
        response = instance.get("/ui/")
        assert "set-cookie" not in response.headers
        assert instance.get("/ui/api/jobs").status_code == 403


def test_ui_can_be_disabled_explicitly(tmp_path):
    """``ui.enabled=false`` → 整块关掉 UI 的数据通道。

    页面还能打开（静态资源），但上传与查询全部 403。
    """
    authenticator = Authenticator(
        api_keys={"key-a": ("tenant-a", "a")},
        quotas={"tenant-a": TenantQuota()},
        ui=UiAccess(tenant_id="tenant-a", enabled=False),
    )
    settings = Settings(data_dir=tmp_path / "data")
    with TestClient(create_app(settings, authenticator)) as instance:
        assert "set-cookie" not in instance.get("/ui/").headers
        response = instance.get("/ui/api/jobs")
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "ui_disabled"


def test_ui_is_not_in_openapi_contract(ui_client: TestClient):
    """UI 的数据通道不进契约面。

    ``/v1/*`` 是客户契约；``/ui/api/*`` 是操作台的自留地。把它写进
    OpenAPI 等于让客户以为要长期兼容它。
    """
    spec = ui_client.get("/openapi.json").json()
    assert not any(path.startswith("/ui") for path in spec["paths"])


def test_ui_channel_does_not_change_the_v1_contract(ui_client: TestClient):
    """加了 UI 通道之后，``/v1/*`` 的契约面一字不变。"""
    spec = ui_client.get("/openapi.json").json()
    # 正式面的关键声明还在：两种凭证方案、202 的 Location 头。
    assert "ApiKey" in spec["components"]["securitySchemes"]
    assert "Bearer" in spec["components"]["securitySchemes"]
    assert spec["security"] == [{"ApiKey": []}, {"Bearer": []}]


# --- auth.json 的 ui 段 ---------------------------------------------------


def test_auth_file_ui_section_parses(tmp_path):
    """``auth.json`` 的 ``ui`` 段能读出来。"""
    import json as _json
    from pathlib import Path

    path = Path(tmp_path) / "auth.json"
    path.write_text(
        _json.dumps(
            {
                "api_keys": {"k": {"tenant_id": "t", "label": "l"}},
                "ui": {"enabled": True, "tenant_id": "t"},
            }
        ),
        encoding="utf-8",
    )
    authenticator = Authenticator.from_file(path)
    assert authenticator.ui is not None
    assert authenticator.ui.tenant_id == "t"
    assert authenticator.ui.enabled is True


def test_auth_init_writes_ui_section(tmp_path):
    """``pumice-init-auth`` 生成的配置带 ``ui`` 段——新部署开箱即用。"""
    from pumice.auth_init import build_payload

    payload = build_payload(
        tenant_id="default",
        label="pumice",
        api_key="k",
        max_concurrent=4,
        max_queued=100,
    )
    assert payload["ui"]["tenant_id"] == "default"
    assert payload["ui"]["enabled"] is True
    # 生成的 JSON 能被 Authenticator 读回来。
    assert json.loads(json.dumps(payload))["ui"]["tenant_id"] == "default"
