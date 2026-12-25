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
    spdx_atoms,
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


def test_license_expression_honours_parentheses():
    """括号必须改变结合顺序——旧实现按 `OR`/`AND` 裸切，括号留在 token 里
    （`(MIT` ≠ `MIT`），**任何带括号的表达式都被误拒**，包括全 permissive 的。

    `(MIT OR Apache-2.0) AND BSD-2-Clause` 三个许可都在白名单里，旧实现返回
    False。
    """
    allowed = frozenset({"MIT", "Apache-2.0", "BSD-2-Clause"})

    assert license_allowed("(MIT OR Apache-2.0) AND BSD-2-Clause", allowed)
    assert license_allowed("MIT AND (Apache-2.0 OR BSD-2-Clause)", allowed)
    assert license_allowed("((MIT))", allowed)
    assert license_allowed("MIT OR (Apache-2.0 AND BSD-2-Clause)", allowed)
    # 括号里的 AND 是收紧：括号内任一不命中，括号整体不命中。
    assert not license_allowed("(MIT AND GPL-3.0-only)", allowed)
    assert license_allowed("(MIT AND GPL-3.0-only) OR BSD-2-Clause", allowed)
    assert not license_allowed("MIT AND (GPL-3.0-only AND BSD-2-Clause)", allowed)
    # AND 优先于 OR：等价于 (MIT AND GPL) OR Apache
    assert license_allowed("MIT AND GPL-3.0-only OR Apache-2.0", allowed)
    assert not license_allowed("MIT AND GPL-3.0-only", allowed)


def test_dual_license_or_lets_receiver_pick_permissive():
    """SPDX 的 `OR` 是双许可：接收方可以选任一分支，只承担那一支的义务。

    所以 `(MIT OR GPL-3.0-only) AND BSD-2-Clause` 可以只承担 MIT + BSD——全
    permissive。括号 AND 才是收紧。
    """
    allowed = frozenset({"MIT", "BSD-2-Clause"})
    assert license_allowed("(MIT OR GPL-3.0-only) AND BSD-2-Clause", allowed)
    assert license_allowed("GPL-3.0-only OR MIT", allowed)
    # 每个 OR 分支都必须能选到 permissive，否则还是有 GPL 义务。
    assert not license_allowed("(GPL-3.0-only OR AGPL-3.0-only) AND MIT", allowed)


def test_malformed_license_expression_fails_closed():
    """解析不了就拒——许可门禁宁可误拒也不能误放。

    误拒只是让人补登记；误放是把 GPL 组件装进私有化镜像。
    """
    allowed = frozenset({"MIT", "Apache-2.0"})
    for broken in (
        "(MIT",  # 括号不配对
        "MIT)",  # 括号不配对
        "MIT AND",  # 悬空尾
        "AND MIT",  # 悬空头
        "()",  # 空括号
        "MIT AND ()",  # 空括号
        "MIT OR OR MIT",  # 连续运算符
        "MIT WITH",  # WITH 悬空
        "MIT WITH (X)",  # WITH 后是括号
        "MIT GPL-3.0-only",  # 空格分隔的多 token（缺运算符）
        "MIT; DROP TABLE",  # 非法字符
    ):
        assert not license_allowed(broken, allowed), f"畸形表达式必须拒：{broken!r}"


def test_with_exception_is_evaluated_as_a_whole():
    """`WITH` 例外当整体查白名单，不拆开看 base。

    例外会改变义务（Classpath exception 豁免源码传染）——拆开判断等于把「带
    例外的 GPL」按「普通 GPL」放行。要放行就整体登记。
    """
    allowed = frozenset({"MIT", "GPL-2.0-only"})
    # base 在白名单里，但带例外后整体不在 → 拒。
    assert not license_allowed("MIT WITH Classpath-exception-2.0", allowed)
    assert not license_allowed("GPL-2.0-only WITH Classpath-exception-2.0", allowed)
    # 整体登记才放行。
    whole = frozenset({"GPL-2.0-only WITH Classpath-exception-2.0"})
    assert license_allowed("GPL-2.0-only WITH Classpath-exception-2.0", whole)


def test_plus_suffix_is_not_stripped():
    """`GPL-2.0+` 意为「2.0 或任何更高版本」，可能落到 GPL-3.0——义务更重。

    旧实现 `removesuffix("+")` 把它按 `GPL-2.0` 放行，低估义务。
    """
    allowed = frozenset({"MIT", "GPL-2.0-only"})
    assert not license_allowed("GPL-2.0+", allowed), "`+` 不能剥——更高版本义务更重"
    assert not license_allowed("MIT+", allowed)


def test_license_id_case_is_significant():
    """license id 大小写敏感——`mit` 不等于 `MIT`。

    运算符（AND/OR/WITH）大小写不敏感，id 敏感。
    """
    allowed = frozenset({"MIT"})
    assert not license_allowed("mit", allowed)
    assert license_allowed("MIT and MIT", allowed)
    assert license_allowed("MIT or MIT", allowed)


def test_spdx_atoms_strips_parentheses():
    """`sbom.py` 的许可漂移检测靠它拆原子——括号不能留在 atom 里。

    旧实现用 `re.split` 切，`(MIT` ≠ `MIT`，带括号的登记表达式一律对不上，
    漂移检查会误报。
    """
    assert spdx_atoms("(MIT OR Apache-2.0) AND BSD-3-Clause") == frozenset(
        {"MIT", "Apache-2.0", "BSD-3-Clause"}
    )
    assert spdx_atoms("MIT") == frozenset({"MIT"})
    # WITH 组合是一个原子。
    assert spdx_atoms("MIT WITH Classpath-exception-2.0") == frozenset(
        {"MIT WITH Classpath-exception-2.0"}
    )
    # 畸形返回空集——漂移检查会报出来，保守方向。
    assert spdx_atoms("") == frozenset()
    assert spdx_atoms("NOASSERTION") == frozenset({"NOASSERTION"})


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


# ── UG-14：GPU 插件位与准入三道闸 ──────────────────────────────────


def _gpu_whitelist(entry: dict[str, str] | None = None):
    """在白名单里登记一个 GPU 插件（或传 None 不登记）。"""
    from dataclasses import replace

    services = {"gpu-demo": entry} if entry is not None else {}
    return replace(load_whitelist(), external_services=services)


def _gpu_spec(name: str = "gpu-demo") -> PluginSpec:
    return _spec(name=name, requires_gpu=True)


def test_gpu_plugin_without_whitelist_entry_is_rejected():
    """第一道闸：GPU 插件必须在 external_services 段登记。"""
    from pumice.external_service import admit_gpu_plugin

    with pytest.raises(AdmissionError) as exc:
        admit_gpu_plugin(_gpu_spec(), _gpu_whitelist(None))
    assert "没有登记" in str(exc.value)


def test_gpu_whitelist_entry_must_declare_requires_gpu():
    """登记了但没写 `requires_gpu` 不算数——算力要求不是默认推定。"""
    from pumice.external_service import admit_gpu_plugin

    with pytest.raises(AdmissionError) as exc:
        admit_gpu_plugin(
            _gpu_spec(),
            _gpu_whitelist({"license_id": "MIT", "service_url_env": "PUMICE_GPU_URL"}),
        )
    assert "requires_gpu" in str(exc.value)


def test_gpu_plugin_needs_global_switch(monkeypatch):
    """第二道闸：`PUMICE_ENABLE_GPU` 不打开就拒——CPU-only 必须可用。"""
    from pumice.external_service import ENV_ENABLE_GPU, admit_gpu_plugin

    monkeypatch.delenv(ENV_ENABLE_GPU, raising=False)
    entry = {"license_id": "MIT", "requires_gpu": True}
    with pytest.raises(AdmissionError) as exc:
        admit_gpu_plugin(_gpu_spec(), _gpu_whitelist(entry))
    assert ENV_ENABLE_GPU in str(exc.value)


def test_gpu_plugin_is_disabled_on_arm64_by_default(monkeypatch):
    """第三道闸：arm64 默认禁用（onnxruntime-gpu 没有 aarch64 wheel）。"""
    from pumice.external_service import (
        ENV_ALLOW_GPU_ARM64,
        ENV_ENABLE_GPU,
        admit_gpu_plugin,
    )

    monkeypatch.setenv(ENV_ENABLE_GPU, "1")
    monkeypatch.delenv(ENV_ALLOW_GPU_ARM64, raising=False)
    monkeypatch.setattr("pumice.external_service.is_arm64", lambda: True)
    monkeypatch.setattr("pumice.external_service.gpu_present", lambda: True)
    entry = {"license_id": "MIT", "requires_gpu": True}
    with pytest.raises(AdmissionError) as exc:
        admit_gpu_plugin(_gpu_spec(), _gpu_whitelist(entry))
    assert ENV_ALLOW_GPU_ARM64 in str(exc.value)


def test_gpu_plugin_passes_three_gates_when_gpu_present(monkeypatch):
    """三道闸都满足（显式允许 arm64 且真的有 GPU）才放行。"""
    from pumice.external_service import (
        ENV_ALLOW_GPU_ARM64,
        ENV_ENABLE_GPU,
        admit_gpu_plugin,
    )

    monkeypatch.setenv(ENV_ENABLE_GPU, "1")
    monkeypatch.setenv(ENV_ALLOW_GPU_ARM64, "1")
    monkeypatch.setattr("pumice.external_service.is_arm64", lambda: True)
    monkeypatch.setattr("pumice.external_service.gpu_present", lambda: True)
    entry = {"license_id": "MIT", "requires_gpu": True}
    admit_gpu_plugin(_gpu_spec(), _gpu_whitelist(entry))


def test_gpu_plugin_rejected_when_machine_has_no_gpu(monkeypatch):
    """开关都开了但没有 GPU —— 仍拒。"""
    from pumice.external_service import ENV_ENABLE_GPU, admit_gpu_plugin

    monkeypatch.setenv(ENV_ENABLE_GPU, "1")
    monkeypatch.setattr("pumice.external_service.is_arm64", lambda: False)
    monkeypatch.setattr("pumice.external_service.gpu_present", lambda: False)
    entry = {"license_id": "MIT", "requires_gpu": True}
    with pytest.raises(AdmissionError) as exc:
        admit_gpu_plugin(_gpu_spec(), _gpu_whitelist(entry))
    assert "GPU" in str(exc.value)


def test_external_service_entry_must_match_license(monkeypatch):
    """外部服务登记的 license_id 与插件声明不一致 → 拒。"""
    from pumice.external_service import admit_external_service_plugin

    entry = {"license_id": "Apache-2.0", "service_url_env": "PUMICE_DEMO_URL"}
    spec = _spec(name="gpu-demo", license_id="MIT", local_service=("127.0.0.1:9",))
    with pytest.raises(AdmissionError) as exc:
        admit_external_service_plugin(spec, _gpu_whitelist(entry))
    assert "license_id" in str(exc.value)


def test_external_service_entry_must_name_its_env_var(monkeypatch):
    """登记了但没有 `service_url_env` → 拒（准入规则不能空转）。"""
    from pumice.external_service import admit_external_service_plugin

    entry = {"license_id": "MIT"}
    spec = _spec(name="gpu-demo", local_service=("127.0.0.1:9",))
    with pytest.raises(AdmissionError) as exc:
        admit_external_service_plugin(spec, _gpu_whitelist(entry))
    assert "service_url_env" in str(exc.value)


def test_external_service_entry_needs_the_env_var_set(monkeypatch):
    """环境变量没设 → 拒；设了 → 放行。"""
    from pumice.external_service import admit_external_service_plugin

    entry = {"license_id": "MIT", "service_url_env": "PUMICE_DEMO_URL"}
    spec = _spec(name="gpu-demo", local_service=("127.0.0.1:9",))
    monkeypatch.delenv("PUMICE_DEMO_URL", raising=False)
    with pytest.raises(AdmissionError) as exc:
        admit_external_service_plugin(spec, _gpu_whitelist(entry))
    assert "PUMICE_DEMO_URL" in str(exc.value)

    monkeypatch.setenv("PUMICE_DEMO_URL", "http://127.0.0.1:9/file_parse")
    admit_external_service_plugin(spec, _gpu_whitelist(entry))
