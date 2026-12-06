"""测试夹具。"""

from __future__ import annotations

import os
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from pumice.auth import Authenticator, TenantQuota
from pumice.config import Settings
from pumice.service.app import create_app


@pytest.fixture
def plugin_module(tmp_path, monkeypatch):
    """写一个临时插件模块，并让内核子进程也能 import 到它。"""

    def _make(name: str, source: str) -> str:
        (tmp_path / f"{name}.py").write_text(source, encoding="utf-8")
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv(
            "PYTHONPATH",
            os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")]),
        )
        monkeypatch.setenv("PUMICE_PLUGIN_MODULES", name)
        return name

    return _make


@pytest.fixture
def auth() -> Authenticator:
    """两个租户：tenant-a 配额宽松，tenant-b 配额为 0（用来触发配额 429）。"""
    return Authenticator(
        api_keys={"key-a": ("tenant-a", "a"), "key-b": ("tenant-b", "b")},
        quotas={
            "tenant-a": TenantQuota(max_concurrent_tasks=4, max_queued_tasks=100),
            "tenant-b": TenantQuota(max_concurrent_tasks=0, max_queued_tasks=0),
        },
    )


@pytest.fixture
def client_factory(tmp_path, auth):
    """按需构造接入层实例，数据目录隔离在 tmp_path 下。"""

    @contextmanager
    def _make(**overrides):
        settings = Settings(data_dir=tmp_path / "data", **overrides)
        with TestClient(create_app(settings, auth)) as instance:
            yield instance

    return _make


@pytest.fixture
def client(client_factory):
    with client_factory() as instance:
        yield instance
