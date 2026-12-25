"""引擎可插拔：外部插件包如何进能力池（ADR-002 注册通道）。

**这套测试盯的四条**：

1. **entry points 发现**：装了第三方引擎包（在 `pyproject.toml` 里声明
   `[project.entry-points."pumice.plugins"]`）就自动进能力池，不用改
   `BUILTIN_MODULES`。
2. **动态注册格式 / 档位**：外部插件可以 `register_format` / `register_tier`
   把自己的能力挂上去，不用改 `formats.py`。
3. **PDF 引擎顺序可覆盖**：`PUMICE_PDF_ENGINES` 改首档顺序（默认 MinerU
   在首位）。
4. **只加载点名模块**：`PUMICE_PLUGIN_MODULES_ONLY=1` 时内置引擎不加载——
   「客户自带引擎集」与测试夹具都要这条开关。
"""

from __future__ import annotations

import pytest

from pumice.plugins.base import EngineContext, FormatSpec, PageResult, PluginSpec, Tier
from pumice.plugins.formats import (
    ENV_PDF_ENGINES,
    FORMAT_BY_ID,
    FORMAT_BY_EXTENSION,
    _pdf_tier,
    register_format,
    register_tier,
)
from pumice.plugins.registry import (
    BUILTIN_MODULES,
    ENTRY_POINT_GROUP,
    PLUGINS,
    REJECTED,
    _entry_point_modules,
    _module_names,
    load_modules,
)
from pumice.schema import TextBlock


# --- entry points 发现 ----------------------------------------------------


def test_entry_point_group_is_the_documented_one():
    """group 名固定为 `pumice.plugins`（ADR-002 写的就是这个）。"""
    assert ENTRY_POINT_GROUP == "pumice.plugins"


def test_entry_point_modules_are_discovered(monkeypatch):
    """装了第三方插件包（有 entry point）就自动被 import。"""

    class FakeEP:
        value = "my_engine.module:register_plugin"

    class FakeEPs(list):
        def select(self, group=None):
            return self

    monkeypatch.setattr(
        "importlib.metadata.entry_points", lambda: FakeEPs([FakeEP()])
    )
    monkeypatch.delenv("PUMICE_PLUGIN_DISCOVERY", raising=False)
    modules = _entry_point_modules()
    assert "my_engine.module" in modules, "entry point 的模块部分要进加载清单"


def test_entry_point_value_without_colon_is_still_usable(monkeypatch):
    """entry point 的 value 可以是裸模块名，不必须带 `:func`。"""

    class FakeEP:
        value = "bare.module"

    class FakeEPs(list):
        def select(self, group=None):
            return self

    monkeypatch.setattr(
        "importlib.metadata.entry_points", lambda: FakeEPs([FakeEP()])
    )
    monkeypatch.delenv("PUMICE_PLUGIN_DISCOVERY", raising=False)
    assert "bare.module" in _entry_point_modules()


def test_plugin_discovery_can_be_switched_off(monkeypatch):
    """`PUMICE_PLUGIN_DISCOVERY=0` 关掉外部发现（气隙或审计场景）。"""

    class FakeEP:
        value = "danger.module:register"

    class FakeEPs(list):
        def select(self, group=None):
            return self

    monkeypatch.setattr(
        "importlib.metadata.entry_points", lambda: FakeEPs([FakeEP()])
    )
    monkeypatch.setenv("PUMICE_PLUGIN_DISCOVERY", "0")
    assert _entry_point_modules() == ()


def test_broken_metadata_does_not_crash_discovery(monkeypatch):
    """元数据损坏不该拖垮服务启动——跳过外部发现，内置栈照常。"""

    def boom():
        raise RuntimeError("corrupt metadata")

    monkeypatch.setattr("importlib.metadata.entry_points", boom)
    monkeypatch.delenv("PUMICE_PLUGIN_DISCOVERY", raising=False)
    assert _entry_point_modules() == ()


# --- 只加载点名模块 -------------------------------------------------------


def test_modules_only_skips_builtins(monkeypatch):
    """`PUMICE_PLUGIN_MODULES_ONLY=1` 时内置模块不加载。"""
    monkeypatch.setenv("PUMICE_PLUGIN_MODULES_ONLY", "1")
    monkeypatch.setenv("PUMICE_PLUGIN_MODULES", "my.engine")
    modules = _module_names()
    assert "my.engine" in modules
    for builtin in BUILTIN_MODULES:
        assert builtin not in modules, f"{builtin} 不该在 only 模式下加载"


def test_modules_default_includes_builtins(monkeypatch):
    monkeypatch.delenv("PUMICE_PLUGIN_MODULES_ONLY", raising=False)
    monkeypatch.delenv("PUMICE_PLUGIN_MODULES", raising=False)
    modules = _module_names()
    for builtin in BUILTIN_MODULES:
        assert builtin in modules


# --- 动态注册格式 / 档位 --------------------------------------------------


def _block(text: str, page: int = 0) -> TextBlock:
    return TextBlock(page_number=page, text=text)


def test_register_tier_appends_and_an_external_plugin_routes(monkeypatch):
    """外部插件把一档挂到已有格式上，路由就能选中它。

    以前要往 pdf 加引擎，只能改 `formats.py` 的 `_PDF_TIER` 元组——那是
    「可插拔」不成立的地方。
    """
    from pumice.router import route

    def fake_engine(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [PageResult(page_number=0, blocks=(_block("外部引擎", 0),))]

    monkeypatch.setitem(
        PLUGINS,
        "external-engine",
        PluginSpec(
            name="external-engine",
            formats=frozenset({"mystery"}),
            license_id="MIT",
            handler=fake_engine,
        ),
    )
    original = FORMAT_BY_ID.get("mystery")
    try:
        register_format(
            FormatSpec(
                "mystery",
                (".mystery",),
                ("application/octet-stream",),
                (Tier(plugins=("nonexistent",)),),
            )
        )
        register_tier("mystery", Tier(plugins=("external-engine",)))

        outcome = route(b"any bytes", "mystery")
        assert [b.text for b in outcome.result.content] == ["外部引擎"]
    finally:
        if original is None:
            FORMAT_BY_ID.pop("mystery", None)
            FORMAT_BY_EXTENSION.pop(".mystery", None)
        else:  # pragma: no cover - 这条格式本来不该在默认表里
            FORMAT_BY_ID["mystery"] = original


def test_register_tier_at_index_zero_takes_priority(monkeypatch):
    """`index=0` 挂到首档之前——比默认引擎先被选中。"""

    def first(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [PageResult(page_number=0, blocks=(_block("首档", 0),))]

    monkeypatch.setitem(
        PLUGINS,
        "front-runner",
        PluginSpec(
            name="front-runner",
            formats=frozenset({"mystery2"}),
            license_id="MIT",
            handler=first,
        ),
    )
    try:
        register_format(
            FormatSpec(
                "mystery2",
                (".mystery2",),
                ("application/octet-stream",),
                (Tier(plugins=("nonexistent",)),),
            )
        )
        register_tier("mystery2", Tier(plugins=("front-runner",)), index=0)
        spec = FORMAT_BY_ID["mystery2"]
        assert spec.tiers[0].plugins == ("front-runner",)
        assert len(spec.tiers) == 2
    finally:
        FORMAT_BY_ID.pop("mystery2", None)
        FORMAT_BY_EXTENSION.pop(".mystery2", None)


def test_register_tier_on_unknown_format_raises():
    """往不存在的格式上挂档位不能静默成功。"""
    with pytest.raises(KeyError):
        register_tier("not-a-format", Tier(plugins=("x",)))


def test_register_format_rejects_extension_conflict():
    """两个格式抢同一个扩展名是配置事故，不应该后一个静静赢。"""
    from pumice.plugins.formats import FORMATS

    taken = FORMATS[0].extensions[0]
    with pytest.raises(ValueError):
        register_format(
            FormatSpec(
                "conflict-format",
                (taken,),
                ("application/octet-stream",),
                (Tier(plugins=("plain-text",)),),
            )
        )
    FORMAT_BY_ID.pop("conflict-format", None)


# --- PDF 引擎顺序可覆盖 ---------------------------------------------------


def test_pdf_default_tier_puts_mineru_first():
    """默认（不设环境变量）时 MinerU 在 PDF 首档首位——这是行业共识与现状。"""
    tier = _pdf_tier()
    assert tier.plugins[0] == "mineru"
    assert "pdf-inspector" in tier.plugins


def test_pdf_engine_order_can_be_overridden_by_env(monkeypatch):
    """`PUMICE_PDF_ENGINES` 改首档顺序——客户只装了一个引擎时用得上。"""
    monkeypatch.setenv(ENV_PDF_ENGINES, "pdf-inspector, pdf-text , mineru")
    tier = _pdf_tier()
    assert tier.plugins == ("pdf-inspector", "pdf-text", "mineru")


def test_empty_env_keeps_the_default(monkeypatch):
    monkeypatch.setenv(ENV_PDF_ENGINES, "  ")
    assert _pdf_tier().plugins == _pdf_tier().plugins
    assert "mineru" in _pdf_tier().plugins


def test_apply_engine_overrides_rewrites_the_live_table(monkeypatch):
    """环境变量在 import 之后才设也要生效（服务启动脚本 / 容器 env）。"""
    from pumice.plugins.formats import apply_engine_overrides

    original = FORMAT_BY_ID["pdf"]
    try:
        monkeypatch.setenv(ENV_PDF_ENGINES, "pdf-text,mineru")
        apply_engine_overrides()
        assert FORMAT_BY_ID["pdf"].tiers[0].plugins == ("pdf-text", "mineru")
        # 后面那档没动
        assert len(FORMAT_BY_ID["pdf"].tiers) == len(original.tiers)
    finally:
        FORMAT_BY_ID["pdf"] = original


# --- 引擎清单（describe_engines） -----------------------------------------


def test_describe_engines_reports_tiers_and_rejections():
    """引擎清单要给出逐档明细与拒绝原因——UI 靠它画「有哪些引擎可选」。"""
    load_modules()
    from pumice.plugins.registry import describe_engines

    payload = describe_engines()
    pdf = payload["formats"]["pdf"]
    assert pdf["ready"] is True
    assert pdf["defaultEngine"] == pdf["engines"][0]
    members = pdf["tiers"][0]["plugins"]
    assert members[0]["name"] == "mineru"
    assert members[0]["available"] is False
    assert members[0]["rejectedReason"], "被拒的插件要带原因"
    assert payload["rejectedPlugins"], "被拒插件列表不该是空的"


def test_engine_readiness_matches_format_available():
    """清单里的 `ready` 与 `format_available` 必须同口径。

    曾经跑偏过：探针只看「有没有可用引擎」不看转换器档，`doc` 在没装
    soffice 的机器上探针报 ready、`format_available('doc')` 是 False。
    """
    from pumice.plugins.registry import describe_engines, format_available

    load_modules()
    payload = describe_engines()
    for format_id, item in payload["formats"].items():
        assert item["ready"] == format_available(format_id), format_id


def test_env_module_registration_reaches_the_pool(monkeypatch, tmp_path):
    """环境变量点名的插件模块 import 后要能进能力池（含准入）。"""
    module_name = "pumice_test_engine_fixture"
    source = (
        "from pumice.plugins.base import PluginSpec\n"
        "from pumice.plugins.registry import register\n"
        "from pumice.schema import TextBlock\n"
        "from pumice.plugins.base import PageResult\n"
        "def handler(data, ctx):\n"
        "    return [PageResult(page_number=0, blocks=(TextBlock(page_number=0, text='env engine'),))]\n"
        "register(PluginSpec(name='env-engine', formats=frozenset({'txt'}),\n"
        "                    license_id='MIT', egress=(), handler=handler))\n"
    )
    (tmp_path / f"{module_name}.py").write_text(source, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("PUMICE_PLUGIN_MODULES", module_name)
    try:
        load_modules()
        assert "env-engine" in PLUGINS
    finally:
        monkeypatch.delenv("PUMICE_PLUGIN_MODULES", raising=False)
        PLUGINS.pop("env-engine", None)
        REJECTED.pop("env-engine", None)
        # 清掉模块缓存，避免污染后续测试
        import sys as _sys

        _sys.modules.pop(module_name, None)


# --- 能力描述层（ADR-016） -------------------------------------------------


def _spec_with(**overrides):
    base = dict(
        name="cap-probe-demo",
        formats=frozenset({"txt"}),
        license_id="MIT",
        handler=lambda data, ctx: [],
        egress=(),
    )
    base.update(overrides)
    return PluginSpec(**base)


def test_unknown_capability_is_rejected_at_registration():
    """受控词表外的能力在注册点拒收——不能让策略按字面静默不匹配。"""
    from pumice.plugins.registry import CANDIDATES, register

    spec = _spec_with(name="bad-cap", capabilities=frozenset({"magic_layout"}))
    try:
        with pytest.raises(ValueError, match="未知能力"):
            register(spec)
        assert "bad-cap" not in CANDIDATES
    finally:
        CANDIDATES.pop("bad-cap", None)


def test_invalid_cost_class_and_page_select_are_rejected():
    from pumice.plugins.registry import register

    with pytest.raises(ValueError, match="cost_class"):
        register(_spec_with(name="bad-cost", cost_class="ultra"))
    with pytest.raises(ValueError, match="page_select"):
        register(_spec_with(name="bad-page", page_select="range"))


def test_plugin_without_capability_declaration_still_registers():
    """旧插件零改动：不声明新字段也能注册（默认值）。"""
    from pumice.plugins.registry import CANDIDATES, register

    spec = _spec_with(name="legacy-no-cap")
    try:
        registered = register(spec)
        assert registered.capabilities == frozenset()
        assert registered.cost_class == "standard"
        assert registered.page_select == "none"
        assert registered.protocol == ""
        assert registered.probe is None
    finally:
        CANDIDATES.pop("legacy-no-cap", None)


def test_identity_rejects_capability_drift_on_reregistration():
    """同名插件只有能力声明不同 → 视为元数据漂移，抛错而不是静默覆盖。"""
    from pumice.plugins.registry import CANDIDATES, register

    name = "cap-drift-demo"
    CANDIDATES.pop(name, None)
    try:
        register(_spec_with(name=name, capabilities=frozenset({"text_layer"})))
        with pytest.raises(ValueError, match="重复注册"):
            register(_spec_with(name=name, capabilities=frozenset({"ocr"})))
        # 完全相同重注册仍放行
        register(_spec_with(name=name, capabilities=frozenset({"text_layer"})))
    finally:
        CANDIDATES.pop(name, None)


def test_describe_engines_exposes_capability_metadata():
    """`/v1/ready` 与 UI 引擎清单共用 describe_engines —— 能力字段要透出。"""
    from pumice.plugins.registry import describe_engines

    load_modules()
    payload = describe_engines()
    pdf = payload["formats"]["pdf"]
    members = {item["name"]: item for tier in pdf["tiers"] for item in tier["plugins"]}

    inspector = members["pdf-inspector"]
    assert "text_layer" in inspector["capabilities"]
    assert "table_structure" in inspector["capabilities"]
    assert inspector["costClass"] == "fast"
    assert inspector["pageSelect"] == "exact"

    # MinerU 在本机被准入拒掉（没设 PUMICE_MINERU_URL）——声明仍在登记表里，
    # 描述清单里按 ADR-016 输出稳定默认形状（空能力），不因拒载丢形状。
    mineru = members["mineru"]
    assert mineru["available"] is False
    assert mineru["capabilities"] == []
    assert mineru["costClass"] == ""

    from pumice.plugins.registry import CANDIDATES

    declared = CANDIDATES["mineru"]
    assert "layout" in declared.capabilities
    assert "table_structure" in declared.capabilities
    assert "ocr" in declared.capabilities
    assert declared.cost_class == "heavy"
    assert declared.page_select == "span"
    assert declared.protocol == "mineru-file_parse/3.2"

    # 每个 member 都有稳定字段形状（含被拒插件）
    for member in members.values():
        assert isinstance(member["capabilities"], list)
        assert isinstance(member["costClass"], str)
        assert isinstance(member["pageSelect"], str)
        assert isinstance(member["protocol"], str)
