"""页级预路由（ADR-017）：策略表、信号派生与候选计划。

**这套测试盯的是 P2 的边界**（不接入 route，行为零变化）：

1. **确定性**：同一输入两次 `pre_route` 产出同一份计划（无耗时、无随机）。
2. **只重排不新增**：候选集合永远等于当前格式档位里的可用引擎集合。
3. **无线索不猜**：`plugin_hint` 非空、没有 probe、probe 返回 None 或抛异常
   时 `pre_route` 返回 None，整条链退回原档位顺序。
4. **策略表**：默认规则、标签派生、`require` 降权、`prefer` 提前、JSON 覆盖
   文件的合法/非法两条路径（非法 → warning + 退回默认）。
5. **span 引擎**：`page_select=span` 的引擎被多段离散页选中时，这些页退回
   档位顺序（避免「按 min..max 解析中间页」的成本放大）。
"""

from __future__ import annotations

import json

import pytest

from pumice.plugins.base import EngineContext, FormatSpec, PluginSpec, Tier
from pumice.plugins.registry import PLUGINS
from pumice.plugins.signals import DocumentSignals, PageSignal
from pumice.routing import pre_route
from pumice.routing.policy import (
    DEFAULT_POLICY,
    ENV_ROUTING_POLICY,
    load_policy,
)
from pumice.routing.preroute import span_segments
from pumice.routing.signals import derive_labels, normalize_signals


def _install(
    monkeypatch,
    name: str,
    formats: set[str] | frozenset[str],
    *,
    capabilities: frozenset[str] | set[str] = frozenset(),
    cost_class: str = "standard",
    page_select: str = "none",
    requires_external: tuple[str, ...] = (),
    probe=None,
) -> None:
    monkeypatch.setitem(
        PLUGINS,
        name,
        PluginSpec(
            name=name,
            formats=frozenset(formats),
            license_id="MIT",
            handler=lambda data, ctx: [],
            egress=(),
            capabilities=frozenset(capabilities),
            cost_class=cost_class,
            page_select=page_select,
            requires_external=requires_external,
            probe=probe,
        ),
    )


def _spec(plugins: tuple[str, ...], format_id: str = "demo") -> FormatSpec:
    return FormatSpec(
        format_id,
        (f".{format_id}",),
        ("application/octet-stream",),
        (Tier(plugins=plugins),),
    )


def _probe(signals: list[PageSignal], source: str = "fake:probe"):
    def run(data: bytes, ctx: EngineContext) -> DocumentSignals | None:
        return DocumentSignals(pages=tuple(signals), page_count=len(signals), source=source)

    return run


# --- 信号 → 标签 -----------------------------------------------------------


def test_derive_labels_covers_every_signal_feature():
    assert derive_labels(PageSignal(page=0)) == ("text",)
    assert derive_labels(PageSignal(page=0, needs_ocr=True)) == ("ocr",)
    assert derive_labels(PageSignal(page=0, has_table=True)) == ("table",)
    assert derive_labels(PageSignal(page=0, has_columns=True)) == ("layout",)
    assert derive_labels(PageSignal(page=0, is_complex=True)) == ("layout",)
    assert derive_labels(PageSignal(page=0, blank=True)) == ("blank",)
    # 多特征并存顺序固定：ocr → table → layout → blank
    assert derive_labels(
        PageSignal(page=0, needs_ocr=True, has_table=True, blank=True)
    ) == ("ocr", "table", "blank")


def test_normalize_signals_converts_one_based_and_sorts():
    doc = DocumentSignals(
        pages=(PageSignal(page=2), PageSignal(page=1), PageSignal(page=0))
    )
    one_based = normalize_signals(doc, one_based=True)
    assert [item.page for item in one_based] == [0, 1]
    assert all(item.page >= 0 for item in normalize_signals(doc))


def test_span_segments_splits_contiguous_runs():
    assert span_segments([0, 1, 3, 4, 5, 9]) == ((0, 1), (3, 5), (9, 9))
    assert span_segments([]) == ()
    assert span_segments([2]) == ((2, 2),)


# --- 无线索不猜 -----------------------------------------------------------


def test_plugin_hint_bypasses_pre_route(monkeypatch):
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"}, cost_class="fast")
    _install(monkeypatch, "heavy", {"demo"}, capabilities={"layout"}, cost_class="heavy")
    _install(
        monkeypatch,
        "fast",
        {"demo"},
        capabilities={"text_layer"},
        cost_class="fast",
        probe=_probe([PageSignal(page=0)]),
    )
    assert pre_route(b"x", "demo", _spec(("fast", "heavy")), plugin_hint="fast") is None


def test_no_probe_means_no_plan(monkeypatch):
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"})
    _install(monkeypatch, "heavy", {"demo"}, capabilities={"layout"})
    assert pre_route(b"x", "demo", _spec(("fast", "heavy"))) is None


def test_probe_returning_none_or_raising_falls_back(monkeypatch):
    _install(
        monkeypatch,
        "a",
        {"demo"},
        capabilities={"text_layer"},
        probe=lambda data, ctx: None,
    )

    def boom(data, ctx):
        raise RuntimeError("probe blew up")

    _install(
        monkeypatch,
        "b",
        {"demo"},
        capabilities={"text_layer"},
        probe=boom,
    )
    assert pre_route(b"x", "demo", _spec(("a", "b"))) is None


def test_unknown_format_means_no_plan():
    assert pre_route(b"x", "no-such-format") is None


# --- 策略表：只重排不新增 ---------------------------------------------------


def test_text_pages_prefer_fast_text_layer_engine(monkeypatch):
    """干净文本页把 fast + text_layer 的引擎排前（当前 = pdf-inspector）。"""
    _install(
        monkeypatch,
        "heavy",
        {"demo"},
        capabilities={"layout", "table_structure"},
        cost_class="heavy",
        probe=_probe([PageSignal(page=0), PageSignal(page=1)]),
    )
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"}, cost_class="fast")
    _install(monkeypatch, "slow", {"demo"}, capabilities={"text_layer"}, cost_class="standard")

    plan = pre_route(b"x", "demo", _spec(("heavy", "fast", "slow")))
    assert plan is not None
    assert plan.policy_version == DEFAULT_POLICY.version
    assert plan.source == "fake:probe"
    assert len(plan.pages) == 2
    for page in plan.pages:
        assert page.labels == ("text",)
        assert page.candidates == ("fast", "heavy", "slow")
        assert page.reason == f"policy:{DEFAULT_POLICY.version}:signal:text"


def test_table_page_prefers_capable_engine(monkeypatch):
    _install(
        monkeypatch,
        "fast",
        {"demo"},
        capabilities={"text_layer", "table_structure"},
        cost_class="fast",
        probe=_probe([PageSignal(page=0, has_table=True)]),
    )
    _install(monkeypatch, "heavy", {"demo"}, capabilities={"layout"}, cost_class="heavy")

    plan = pre_route(b"x", "demo", _spec(("heavy", "fast")))
    assert plan is not None
    assert plan.pages[0].candidates == ("fast", "heavy")
    assert plan.pages[0].reason == f"policy:{DEFAULT_POLICY.version}:signal:table"


def test_require_demotes_incapable_engines_but_keeps_them(monkeypatch):
    """`require` 是降权不是删除：没声明能力的引擎留在候选里兜底。"""
    _install(
        monkeypatch,
        "heavy",
        {"demo"},
        capabilities={"table_structure"},
        cost_class="heavy",
        probe=_probe([PageSignal(page=0, has_table=True)]),
    )
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"}, cost_class="fast")

    plan = pre_route(b"x", "demo", _spec(("fast", "heavy")))
    assert plan is not None
    assert plan.pages[0].candidates == ("heavy", "fast")


def test_rule_with_no_capable_engine_leaves_page_unplanned(monkeypatch):
    """没有任何引擎声明要求的能力 → 该页不写计划，回档位顺序。"""
    _install(
        monkeypatch,
        "a",
        {"demo"},
        capabilities={"text_layer"},
        probe=_probe([PageSignal(page=0, needs_ocr=True)]),
    )
    _install(monkeypatch, "b", {"demo"}, capabilities={"text_layer"})
    assert pre_route(b"x", "demo", _spec(("a", "b"))) is None


def test_blank_page_is_not_reordered(monkeypatch):
    _install(
        monkeypatch,
        "heavy",
        {"demo"},
        capabilities={"layout"},
        cost_class="heavy",
        probe=_probe([PageSignal(page=0, blank=True)]),
    )
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"}, cost_class="fast")
    assert pre_route(b"x", "demo", _spec(("heavy", "fast"))) is None


def test_skip_engines_are_excluded_from_candidates(monkeypatch):
    _install(
        monkeypatch,
        "heavy",
        {"demo"},
        capabilities={"layout"},
        cost_class="heavy",
        probe=_probe([PageSignal(page=0)]),
    )
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"}, cost_class="fast")
    _install(monkeypatch, "slow", {"demo"}, capabilities={"text_layer"}, cost_class="standard")

    plan = pre_route(b"x", "demo", _spec(("heavy", "fast", "slow")), skip=("slow",))
    assert plan is not None
    assert plan.pages[0].candidates == ("fast", "heavy")
    assert "slow" not in plan.pages[0].candidates


def test_unavailable_engines_are_excluded(monkeypatch):
    """缺依赖的插件不进候选（available() 为 False）。"""
    _install(
        monkeypatch, "missing-dep", {"demo"},
        capabilities={"layout"}, cost_class="heavy",
        requires_external=("definitely-not-a-real-binary-xyz",),
    )
    _install(monkeypatch, "slow", {"demo"}, capabilities={"text_layer"})
    _install(
        monkeypatch, "fast", {"demo"},
        capabilities={"text_layer"}, cost_class="fast",
        probe=_probe([PageSignal(page=0)]),
    )
    plan = pre_route(b"x", "demo", _spec(("missing-dep", "slow", "fast")))
    assert plan is not None
    assert plan.pages[0].candidates == ("fast", "slow")


def test_converter_tiers_are_not_part_of_candidates(monkeypatch):
    """带转换器的档位作用在转换后的文档上，页号不同，不能进候选。"""
    def _convert(data: bytes, ctx: EngineContext) -> bytes:
        return data

    _install(
        monkeypatch,
        "fast",
        {"demo"},
        capabilities={"text_layer"},
        cost_class="fast",
        probe=_probe([PageSignal(page=0)]),
    )
    _install(monkeypatch, "heavy", {"demo"}, capabilities={"layout"})
    monkeypatch.setitem(
        PLUGINS,
        "conv",
        PluginSpec(
            name="conv",
            formats=frozenset({"demo"}),
            license_id="MIT",
            converter=_convert,
            output_format="demo2",
            egress=(),
        ),
    )
    _install(monkeypatch, "other", {"demo2"}, capabilities={"text_layer"})
    spec = FormatSpec(
        "demo",
        (".demo",),
        ("application/octet-stream",),
        (Tier(plugins=("heavy", "fast")), Tier(plugins=("other",), converter="conv")),
    )
    plan = pre_route(b"x", "demo", spec)
    assert plan is not None
    assert plan.pages[0].candidates == ("fast", "heavy")
    assert "other" not in plan.pages[0].candidates


# --- span 引擎的离散页约束 --------------------------------------------------


def test_span_engine_selected_for_discrete_pages_is_demoted(monkeypatch):
    """span 引擎被多段离散页选中时，这些页回档位顺序（不写计划）。"""
    _install(
        monkeypatch,
        "heavy",
        {"demo"},
        capabilities={"table_structure"},
        cost_class="heavy",
        page_select="span",
        probe=_probe(
            [
                PageSignal(page=0, has_table=True),
                PageSignal(page=1),
                PageSignal(page=2, has_table=True),
            ]
        ),
    )
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"}, cost_class="fast")

    # 第 0、2 页被 heavy 选中但两页离散 → 退回档位顺序；第 1 页按 text 规则
    # 重排后与原顺序相同 → 也不写计划。全部无计划 → 返回 None。
    assert pre_route(b"x", "demo", _spec(("fast", "heavy"))) is None


def test_span_engine_kept_when_pages_are_contiguous(monkeypatch):
    _install(
        monkeypatch,
        "heavy",
        {"demo"},
        capabilities={"table_structure"},
        cost_class="heavy",
        page_select="span",
        probe=_probe(
            [
                PageSignal(page=0, has_table=True),
                PageSignal(page=1, has_table=True),
            ]
        ),
    )
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"}, cost_class="fast")

    plan = pre_route(b"x", "demo", _spec(("fast", "heavy")))
    assert plan is not None
    assert [page.page for page in plan.pages] == [0, 1]
    assert all(page.candidates[0] == "heavy" for page in plan.pages)


# --- 确定性 -----------------------------------------------------------------


def test_plan_is_deterministic(monkeypatch):
    """同一输入两次产出完全一致（无耗时字段、无随机）。"""
    _install(
        monkeypatch,
        "heavy",
        {"demo"},
        capabilities={"layout"},
        cost_class="heavy",
        probe=_probe([PageSignal(page=0), PageSignal(page=1, needs_ocr=True)]),
    )
    _install(monkeypatch, "fast", {"demo"}, capabilities={"text_layer"}, cost_class="fast")
    spec = _spec(("heavy", "fast"))

    first = pre_route(b"x", "demo", spec)
    assert first == pre_route(b"x", "demo", spec)
    assert first is not None
    # 决策记录里没有耗时字段
    for page in first.pages:
        assert not any("ms" in key.lower() or "time" in key.lower() for key in vars(page))


# --- 策略表 JSON 覆盖 -------------------------------------------------------


def test_policy_file_override_and_validation(monkeypatch, tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(
        json.dumps(
            {
                "version": "test-1",
                "rules": [{"when": ["text"], "prefer": ["heavy"], "reason": "override:text"}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv(ENV_ROUTING_POLICY, str(path))
    policy = load_policy()
    assert policy.version == "test-1"
    assert policy.rules[0].prefer == ("heavy",)
    assert policy.rules[0].when == frozenset({"text"})


def test_broken_policy_file_falls_back_to_default(monkeypatch, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv(ENV_ROUTING_POLICY, str(path))
    assert load_policy() == DEFAULT_POLICY


def test_policy_rejects_unknown_labels_capabilities_and_cost():
    from pumice.routing.policy import parse_policy

    with pytest.raises(ValueError, match="未知页标签"):
        parse_policy({"version": "v", "rules": [{"when": ["weird"], "reason": "r"}]})
    with pytest.raises(ValueError, match="未知能力"):
        parse_policy(
            {"version": "v", "rules": [{"when": ["text"], "require": ["magic"], "reason": "r"}]}
        )
    with pytest.raises(ValueError, match="cost_class"):
        parse_policy(
            {
                "version": "v",
                "rules": [{"when": ["text"], "preferCostClass": "ultra", "reason": "r"}],
            }
        )
    with pytest.raises(ValueError, match="reason"):
        parse_policy({"version": "v", "rules": [{"when": ["text"]}]})


# --- 真实引擎接线的端到端（pdf-inspector 探针） ------------------------------


def test_real_pdf_inspector_probe_drives_text_pages_to_fast_engine(monkeypatch):
    """真实 PDF：干净文本页 → 计划里 pdf-inspector 排前（MinerU 被拒时只有它）。

    用 reportlab 现场造一份 2 页文本 PDF；`load_modules()` 后 pdf-inspector 的
    probe 已登记。MinerU 默认被准入拒掉，所以档位可用集只有本地引擎。
    """
    import io

    from pumice.plugins.formats import FORMAT_BY_ID
    from pumice.plugins.registry import load_modules

    load_modules()
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    for index in range(2):
        pdf.setFont("Helvetica", 12)
        for line in range(6):
            pdf.drawString(
                60,
                760 - line * 18,
                f"Page {index} line {line} with enough characters for text layer.",
            )
        pdf.showPage()
    pdf.save()

    # 本机默认 MinerU 被准入拒掉（没有 PUMICE_MINERU_URL），档位里
    # pdf-inspector 本来就排第一——预路由没有可重排的余地。这里装一个可用
    # 的 heavy 引擎模拟「MinerU 已配置」，才能验证文本页被排前。
    monkeypatch.setitem(
        PLUGINS,
        "mineru",
        PluginSpec(
            name="mineru",
            formats=frozenset({"pdf"}),
            license_id="MIT",
            handler=lambda data, ctx: [],
            egress=(),
            capabilities=frozenset({"layout", "table_structure", "ocr"}),
            cost_class="heavy",
            page_select="span",
        ),
    )
    spec = FORMAT_BY_ID["pdf"]
    plan = pre_route(buffer.getvalue(), "pdf", spec)
    assert plan is not None
    assert plan.source == "pdf-inspector:classify"
    assert plan.pages, "干净文本页应该产出计划（fast 引擎排前）"
    for page in plan.pages:
        assert page.candidates[0] == "pdf-inspector"
        assert page.labels == ("text",)
