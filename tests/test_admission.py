"""组件准入门禁（ADR-009）：许可白名单、外呼面声明、例外通道。

门禁在插件加载点生效：不合规的插件不进能力池，原因留在 REJECTED 里。
"""

from __future__ import annotations

import pytest

from pumice.admission import (
    ENV_AIRGAP,
    ENV_EXCEPTION_PLUGINS,
    AdmissionError,
    admit_plugin,
    airgap_enabled,
    license_allowed,
    load_whitelist,
)
from pumice.plugins.base import PluginSpec
from pumice.plugins.registry import PLUGINS, REJECTED, load_modules


def _spec(name: str = "demo", **kwargs) -> PluginSpec:
    kwargs.setdefault("formats", frozenset({"pdf"}))
    kwargs.setdefault("license_id", "MIT")
    kwargs.setdefault("handler", lambda data, ctx: [])
    kwargs.setdefault("egress", ())
    return PluginSpec(name=name, **kwargs)


def _failure_reason(spec: PluginSpec, monkeypatch, **env: str) -> str:
    """过门禁；被拒时返回原因，通过时返回空串。"""
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    try:
        admit_plugin(spec, load_whitelist())
    except AdmissionError as exc:
        return str(exc)
    return ""


def test_whitelist_never_admits_copyleft():
    """AGPL / GPL 系 / OpenRAIL 系一律不在默认栈（ADR-009 细则 1）。"""
    whitelist = load_whitelist()
    for license_id in whitelist.default_licenses:
        assert "GPL" not in license_id.upper()
        assert "OPENRAIL" not in license_id.upper()


def test_agpl_dependency_is_rejected(monkeypatch):
    """M3 验收：声明 AGPL-3.0 的依赖被白名单门禁拦下。"""
    reason = _failure_reason(_spec(license_id="AGPL-3.0"), monkeypatch)

    assert reason != ""
    assert "AGPL-3.0" in reason
    assert "不在白名单" in reason


def test_permissive_license_is_admitted(monkeypatch):
    assert _failure_reason(_spec(license_id="Apache-2.0"), monkeypatch) == ""


def test_unknown_license_is_rejected(monkeypatch):
    reason = _failure_reason(_spec(license_id="WTFPL"), monkeypatch)

    assert "WTFPL" in reason


def test_egress_must_be_declared(monkeypatch):
    """外呼面字段必填——没声明的插件不许进栈（NFR-SEC-12）。"""
    reason = _failure_reason(_spec(egress=None), monkeypatch)

    assert "必须声明外呼面" in reason


def test_airgap_rejects_plugin_with_egress(monkeypatch):
    """气隙模式下，声明了外呼的插件拒载。"""
    reason = _failure_reason(
        _spec(egress=("https://telemetry.example",)),
        monkeypatch,
        **{ENV_AIRGAP: "1"},
    )

    assert "气隙模式" in reason
    assert "telemetry.example" in reason


def test_airgap_flag_only_accepts_truthy(monkeypatch):
    """Pumice 的开关只认 1/true，不学 unstructured 的「任意非空值」（ADR-008 细则 3）。"""
    monkeypatch.setenv(ENV_AIRGAP, "false")
    assert airgap_enabled() is False
    monkeypatch.setenv(ENV_AIRGAP, "1")
    assert airgap_enabled() is True


def test_exception_plugin_needs_customer_opt_in(monkeypatch):
    """例外组件：客户在环境变量里点名才进栈（ADR-009 细则 2）。"""
    spec = _spec(name="soffice-pdf", license_id="MPL-2.0", exception=True)

    reason = _failure_reason(spec, monkeypatch)
    assert ENV_EXCEPTION_PLUGINS in reason

    assert _failure_reason(spec, monkeypatch, **{ENV_EXCEPTION_PLUGINS: "soffice-pdf"}) == ""


def test_exception_plugin_must_be_registered_in_whitelist(monkeypatch):
    """白名单文件里没登记的例外组件不许进栈。"""
    spec = _spec(name="mystery", license_id="MPL-2.0", exception=True)

    reason = _failure_reason(spec, monkeypatch, **{ENV_EXCEPTION_PLUGINS: "mystery"})

    assert "没有登记" in reason


def test_exception_license_must_match_whitelist(monkeypatch):
    """例外登记的 license_id 与插件声明的不一致时报错。"""
    spec = _spec(name="soffice-pdf", license_id="GPL-3.0-only", exception=True)

    reason = _failure_reason(spec, monkeypatch, **{ENV_EXCEPTION_PLUGINS: "soffice-pdf"})

    assert "不一致" in reason


def test_license_expression_semantics():
    allowed = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause"})

    assert license_allowed("MIT", allowed)
    assert license_allowed("Apache-2.0 OR BSD-3-Clause", allowed), "OR 任一分支命中即可"
    assert license_allowed("Apache-2.0 AND BSD-2-Clause", allowed), "AND 要求全中"
    assert not license_allowed("Apache-2.0 AND GPL-3.0-only", allowed)
    assert not license_allowed("GPL-2.0-only", allowed)
    assert not license_allowed("NOASSERTION", allowed), "没查过不等于可以用"
    assert not license_allowed("", allowed)


def test_missing_whitelist_file_fails_closed():
    with pytest.raises(AdmissionError):
        load_whitelist("/nonexistent/license-whitelist.json")


def test_default_stack_excludes_copyleft_plugins():
    """默认栈不含 GPL 系组件——它们走例外通道（ADR-009 细则 2）。"""
    load_modules()

    assert "pdf-text" in PLUGINS, "permissive 组件照常进栈"
    assert "pdftotext" not in PLUGINS
    assert "soffice-pdf" not in PLUGINS
    assert ENV_EXCEPTION_PLUGINS in REJECTED["pdftotext"], "GPL 系组件等客户点名"
    assert ENV_EXCEPTION_PLUGINS in REJECTED["soffice-pdf"], "MPL 组件等客户点名"
