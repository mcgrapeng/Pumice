"""私有化交付的上手路径测试。

客户第一次部署会依次做：生成认证配置 → 起服务 → 健康检查 → 部署自检。
这些环节任何一处出错，客户就卡住了——所以都要有断言。
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from pumice.auth_init import main as init_auth_main
from pumice.config import Settings
from pumice.service.app import create_app


# --- 认证配置生成 -----------------------------------------------------


def test_init_auth_creates_a_usable_file(tmp_path):
    output = tmp_path / "auth.json"
    assert init_auth_main(["--output", str(output)]) == 0

    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["api_keys"]
    key = next(iter(payload["api_keys"]))
    assert payload["api_keys"][key]["tenant_id"] == "default"
    assert payload["tenants"]["default"]["max_concurrent_tasks"] > 0


def test_init_auth_file_is_owner_only(tmp_path):
    """里面有明文 Key——只让属主可读。"""
    output = tmp_path / "auth.json"
    init_auth_main(["--output", str(output)])
    assert output.stat().st_mode & 0o077 == 0


def test_init_auth_does_not_overwrite_existing_file(tmp_path):
    """覆盖已有配置会把客户配好的 Key 冲掉。"""
    output = tmp_path / "auth.json"
    init_auth_main(["--output", str(output)])
    original = output.read_text(encoding="utf-8")

    assert init_auth_main(["--output", str(output)]) != 0
    assert output.read_text(encoding="utf-8") == original


def test_init_auth_force_overwrites(tmp_path):
    output = tmp_path / "auth.json"
    init_auth_main(["--output", str(output)])
    assert init_auth_main(["--output", str(output), "--force"]) == 0


def test_generated_auth_file_is_accepted_by_the_authenticator(tmp_path):
    """生成的配置必须真能被服务读——否则客户起服务就是 401。"""
    from pumice.auth import load_authenticator

    output = tmp_path / "auth.json"
    init_auth_main(["--output", str(output)])
    authenticator = load_authenticator(output)
    key = next(iter(json.loads(output.read_text(encoding="utf-8"))["api_keys"]))
    identity = authenticator.authenticate(key, None)
    assert identity.tenant_id == "default"


# --- 部署自检端点 -----------------------------------------------------


def _client(tmp_path: Path) -> TestClient:
    settings = Settings(data_dir=tmp_path / "data")
    return TestClient(create_app(settings))


def test_ready_reports_whether_each_format_can_be_parsed(tmp_path):
    with _client(tmp_path) as client:
        resp = client.get("/v1/ready")
    assert resp.status_code == 200
    payload = resp.json()

    assert "formats" in payload
    # 纯文本与 Markdown 不依赖任何外部二进制，必须就绪
    assert payload["formats"]["txt"]["ready"] is True
    assert payload["formats"]["markdown"]["ready"] is True
    assert "plain-text" in payload["formats"]["txt"]["engines"]


def test_ready_reports_auth_and_mineru_configuration(tmp_path):
    with _client(tmp_path) as client:
        payload = client.get("/v1/ready").json()
    assert payload["authConfigured"] is False
    assert "mineruConfigured" in payload
    assert "airGap" in payload


def test_ready_lists_rejected_plugins_with_reasons(tmp_path):
    """被拒插件要给原因——客户要知道自己少了什么、怎么开。"""
    with _client(tmp_path) as client:
        payload = client.get("/v1/ready").json()
    rejected = payload["rejectedPlugins"]
    # 未点名时，许可例外通道的插件必须被拒且带原因
    assert rejected
    for reason in rejected.values():
        assert reason
