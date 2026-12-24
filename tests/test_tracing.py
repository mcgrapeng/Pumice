"""OTel trace 验收（NFR-OBS-1 / NFR-OBS-5）。

NFR-OBS-1 要求：每个文件解析一条 trace，span 覆盖「内容嗅探 → 引擎选择 →
解析各阶段 → 输出组装 → 持久化」，且层级完整。

此前 `setup_tracing` 只注册了 TracerProvider，全仓没有一处开 span——这条
P0 验收是空的。这里用 InMemorySpanExporter 断言 span 真的建立且父子关系
成立，不依赖网络与 collector。
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

opentelemetry = pytest.importorskip("opentelemetry")
from opentelemetry import trace  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)

import pumice.observability as obs  # noqa: E402
from pumice.config import Settings  # noqa: E402
from pumice.service.app import create_app  # noqa: E402


def _auth_file(tmp_path: Path) -> str:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "auth.json"
    path.write_text(
        json.dumps(
            {
                "api_keys": {"k1": {"tenant_id": "tenant-a", "label": "t"}},
                "tenants": {"tenant-a": {"max_concurrent_tasks": 4, "max_queued_tasks": 100}},
            }
        ),
        encoding="utf-8",
    )
    return str(path)


@pytest.fixture(scope="module")
def exporter():
    """进程内只装一个 provider（OTel 不允许重复 set）。"""
    provider = TracerProvider()
    exp = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exp))
    trace.set_tracer_provider(provider)
    yield exp


@pytest.fixture
def exported(exporter):
    exporter.clear()
    return exporter


def test_noop_span_when_tracing_is_off():
    """不配端点时 `span()` 不建对象、不报错——热路径零开销（NFR-OFF-6）。"""
    with obs.span("pumice.test.noop", **{"pumice.format": "txt"}) as s:
        s.set_attribute("k", "v")
        s.record_exception(RuntimeError("x"))


def test_spans_nest_into_a_parent_child_tree(exported):
    """父子关系成立：内层 span 的 parent 是外层 span。"""
    with obs.span("pumice.job.parse", **{"pumice.task.id": "t1"}):
        with obs.span("pumice.kernel.parse", **{"pumice.format": "txt"}):
            pass

    spans = {s.name: s for s in exported.get_finished_spans()}

    assert "pumice.job.parse" in spans
    assert "pumice.kernel.parse" in spans
    child = spans["pumice.kernel.parse"]
    parent = spans["pumice.job.parse"]
    assert child.parent is not None
    assert child.parent.span_id == parent.context.span_id
    assert child.attributes["pumice.format"] == "txt"


def test_parse_task_creates_submit_and_parse_spans(tmp_path, exported):
    """一次同步解析要产生 submit / parse / kernel.parse / persist 四类 span。"""
    auth = _auth_file(tmp_path)
    settings = Settings(data_dir=tmp_path / "data", auth_file=Path(auth))
    with TestClient(create_app(settings)) as client:
        resp = client.post(
            "/v1/parse",
            files={"file": ("a.txt", b"hello world", "text/plain")},
            headers={"X-Pumice-Api-Key": "k1"},
        )
        assert resp.status_code == 200, resp.text

    names = {s.name for s in exported.get_finished_spans()}

    assert "pumice.job.submit" in names
    assert "pumice.job.parse" in names
    assert "pumice.kernel.parse" in names
    assert "pumice.job.persist" in names
