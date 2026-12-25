"""分层路由与逐页降级（M2 验收：同一文件不同页走不同路径）。

用假引擎替身驱动路由：档位顺序、页命名空间、降级标记都是路由自己的
逻辑，不依赖具体引擎是否装得上。
"""

from __future__ import annotations

import pytest

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, FormatSpec, PageResult, PluginSpec, Tier
from pumice.plugins.formats import FORMAT_BY_ID
from pumice.plugins.registry import PLUGINS
from pumice.plugins.signals import DocumentSignals, PageSignal
from pumice.router import route
from pumice.routing.preroute import PagePlan, PreRoutePlan
from pumice.schema import TextBlock


def _block(text: str, page: int = 0) -> TextBlock:
    return TextBlock(page_number=page, text=text)


def _install(monkeypatch, name: str, formats: set[str], handler) -> None:
    monkeypatch.setitem(
        PLUGINS,
        name,
        PluginSpec(
            name=name, formats=frozenset(formats), license_id="MIT", handler=handler
        ),
    )


def _install_format(monkeypatch, format_id: str, tiers: tuple[Tier, ...]) -> None:
    spec = FormatSpec(format_id, (f".{format_id}",), ("application/octet-stream",), tiers)
    monkeypatch.setitem(FORMAT_BY_ID, format_id, spec)


def test_pages_escalate_independently(monkeypatch):
    """文本页留在文本层，扫描页升到 OCR——按页判定，不按文件（ADR-005）。"""

    def fake_text(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=0, blocks=(_block("文本页", 0),), engine_id="fake-text"),
            PageResult(page_number=1, blocks=(), engine_id="fake-text"),
        ]

    def fake_ocr(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=1, blocks=(_block("扫描页", 1),), engine_id="fake-ocr"),
        ]

    _install(monkeypatch, "fake-text", {"pdf"}, fake_text)
    _install(monkeypatch, "fake-ocr", {"pdf"}, fake_ocr)
    _install_format(
        monkeypatch,
        "pdf",
        (Tier(plugins=("fake-text",)), Tier(plugins=("fake-ocr",))),
    )

    outcome = route(b"%PDF-1.7", "pdf")

    assert [block.text for block in outcome.result.content] == ["文本页", "扫描页"]
    assert outcome.result.extra["engine__pages"] == {"0": "fake-text", "1": "fake-ocr"}
    assert outcome.result.diagnostics.degraded is True
    assert outcome.result.diagnostics.degraded_from == "fake-text"
    assert outcome.result.diagnostics.degraded_to == "fake-ocr"
    assert outcome.result.diagnostics.degraded_reason == "page_escalated"


def test_converter_resets_page_namespace(monkeypatch):
    """转换器换了文档形态，页语义随之重来——不能按序混填。"""

    def fake_office(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=0, blocks=(_block("工作表 1", 0),), engine_id="fake-office"),
            PageResult(page_number=1, blocks=(), engine_id="fake-office"),
        ]

    def fake_convert(data: bytes, ctx: EngineContext) -> bytes:
        return b"%PDF-1.7 converted"

    def fake_text(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=0, blocks=(_block("渲染页", 0),), engine_id="fake-text")
        ]

    _install(monkeypatch, "fake-office", {"docx"}, fake_office)
    _install(monkeypatch, "fake-text", {"pdf"}, fake_text)
    monkeypatch.setitem(
        PLUGINS,
        "fake-convert",
        PluginSpec(
            name="fake-convert",
            formats=frozenset({"docx"}),
            license_id="MIT",
            converter=fake_convert,
            output_format="pdf",
        ),
    )
    _install_format(
        monkeypatch,
        "docx",
        (
            Tier(plugins=("fake-office",)),
            Tier(plugins=("fake-text",), converter="fake-convert"),
        ),
    )

    outcome = route(b"docx bytes", "docx")

    assert [block.text for block in outcome.result.content] == ["渲染页"]
    assert outcome.result.diagnostics.degraded_reason == "render_ocr"
    assert outcome.result.diagnostics.degraded_from == "fake-office"


def test_escalated_page_blocks_same_tier_and_falls_back(monkeypatch):
    """显式 escalate 的页不能交给同档备份引擎，且升档失败时保留最佳文本。"""
    calls: list[str] = []

    def fake_text(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append("text")
        return [
            PageResult(
                page_number=0,
                blocks=(),
                engine_id="fake-text",
                escalate=True,
                fallback_blocks=(_block("回退文本", 0),),
            ),
            PageResult(page_number=1, blocks=(_block("正常文本", 1),), engine_id="fake-text"),
        ]

    def fake_backup(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append("backup")
        return [PageResult(page_number=0, blocks=(_block("同档不应接管", 0),), engine_id="fake-backup")]

    def fake_ocr(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append("ocr")
        raise ParseError("unsupported", "没有可用 OCR")

    _install(monkeypatch, "fake-text", {"pdf"}, fake_text)
    _install(monkeypatch, "fake-backup", {"pdf"}, fake_backup)
    _install(monkeypatch, "fake-ocr", {"pdf"}, fake_ocr)
    _install_format(
        monkeypatch,
        "pdf",
        (
            Tier(plugins=("fake-text", "fake-backup")),
            Tier(plugins=("fake-ocr",)),
        ),
    )

    outcome = route(b"%PDF-1.7", "pdf")

    assert [block.text for block in outcome.result.content] == ["回退文本", "正常文本"]
    assert outcome.result.extra["engine__pages"] == {"0": "fake-text", "1": "fake-text"}
    assert "ocr_fallback_text:0" in outcome.result.diagnostics.warnings
    assert outcome.result.diagnostics.degraded is True
    assert outcome.result.diagnostics.degraded_from == "fake-text"
    assert outcome.result.diagnostics.degraded_to == "fake-ocr"
    assert "backup" not in calls
    assert "ocr" in calls


def test_engine_failure_is_reported_with_events(monkeypatch):
    """全档位没产出内容时，引擎错误与逐引擎事件一起出去（宿主要喂熔断）。"""

    def fake_broken(data: bytes, ctx: EngineContext) -> list[PageResult]:
        raise ParseError("corrupt", "文件坏了")

    _install(monkeypatch, "fake-broken", {"pdf"}, fake_broken)
    _install_format(monkeypatch, "pdf", (Tier(plugins=("fake-broken",)),))

    outcome = route(b"%PDF-1.7", "pdf")

    assert outcome.error is not None
    assert outcome.error.code == "corrupt"
    assert outcome.events == [{"plugin": "fake-broken", "outcome": "failed"}]


def test_unsupported_is_not_counted_as_engine_failure(monkeypatch):
    """引擎说"我处理不了"是配置问题，不该计入熔断计数。"""

    def fake_unsupported(data: bytes, ctx: EngineContext) -> list[PageResult]:
        raise ParseError("unsupported", "环境里没有这个工具")

    _install(monkeypatch, "fake-unsupported", {"pdf"}, fake_unsupported)
    _install_format(monkeypatch, "pdf", (Tier(plugins=("fake-unsupported",)),))

    outcome = route(b"%PDF-1.7", "pdf")

    assert outcome.events == [{"plugin": "fake-unsupported", "outcome": "unavailable"}]


def test_skipped_engine_is_reported(monkeypatch):
    """熔断打开的引擎被剔除，并留下告警。"""

    def fake_text(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=0, blocks=(_block("文本", 0),), engine_id="fake-text")
        ]

    _install(monkeypatch, "fake-text", {"pdf"}, fake_text)
    _install_format(monkeypatch, "pdf", (Tier(plugins=("fake-text",)),))

    outcome = route(b"%PDF-1.7", "pdf", skip=("fake-text",))

    assert outcome.result.content == []
    assert outcome.events == [{"plugin": "fake-text", "outcome": "skipped"}]
    assert "circuit_open:fake-text" in outcome.result.diagnostics.warnings


def test_unknown_format_is_rejected():
    with pytest.raises(ParseError) as excinfo:
        route(b"x", "nope")

    assert excinfo.value.code == "unsupported"


def _check_conservation(metrics: dict) -> None:
    """research/15 §3.4 的守恒式：块不能凭空多出来，也不能凭空消失。"""
    lhs = (
        metrics["blocksProducedTotal"]
        - metrics["blocksDroppedDuplicatePage"]
        - metrics["blocksDroppedByConverter"]
        + metrics["blocksFallback"]
    )
    assert lhs == metrics["blocksFinal"]


def test_telemetry_conservation_holds_on_the_degraded_path(monkeypatch):
    """升档页的 fallback_blocks 要进守恒式（否则对不上账）。"""

    def fake_text(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=0, blocks=(_block("文本页", 0),), engine_id="fake-text"),
            PageResult(
                page_number=1,
                blocks=(),
                escalate=True,
                fallback_blocks=(_block("尽力文本", 1),),
                engine_id="fake-text",
            ),
        ]

    _install(monkeypatch, "fake-text", {"pdf"}, fake_text)
    _install_format(monkeypatch, "pdf", (Tier(plugins=("fake-text",)),))

    outcome = route(b"%PDF-1.7", "pdf")

    metrics = outcome.telemetry["metrics"]
    _check_conservation(metrics)
    assert metrics["pagesFallback"] == 1
    assert metrics["blocksFallback"] == 1
    assert metrics["blocksFinal"] == 2


def test_telemetry_tiers_record_per_tier_blocks(monkeypatch):
    """每档都要有进/出计数与耗时——否则界面上的降级阶梯是空的。"""

    def fake_text(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=0, blocks=(_block("文本页", 0),), engine_id="fake-text"),
            PageResult(page_number=1, blocks=(), escalate=True, engine_id="fake-text"),
        ]

    def fake_ocr(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=1, blocks=(_block("扫描页", 1),), engine_id="fake-ocr")
        ]

    _install(monkeypatch, "fake-text", {"pdf"}, fake_text)
    _install(monkeypatch, "fake-ocr", {"pdf"}, fake_ocr)
    _install_format(
        monkeypatch, "pdf", (Tier(plugins=("fake-text",)), Tier(plugins=("fake-ocr",)))
    )

    outcome = route(b"%PDF-1.7", "pdf")

    tiers = outcome.telemetry["tiers"]
    assert [t["tier"] for t in tiers] == [0, 1]
    assert tiers[0]["pagesFilled"] == 1 and tiers[0]["pagesEscalated"] == 1
    assert tiers[1]["pagesFilled"] == 1
    assert all(isinstance(t["durationMs"], float) for t in tiers)
    _check_conservation(outcome.telemetry["metrics"])


def test_telemetry_conservation_holds_across_a_converter(monkeypatch):
    """转换器重置页命名空间时，被丢掉的已填页块必须计入守恒式。"""

    def to_pdf(raw: bytes, ctx: EngineContext) -> bytes:
        return b"%PDF-1.7 converted"

    def fake_source(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [
            PageResult(page_number=0, blocks=(_block("转换前", 0),), engine_id="fake-src"),
            PageResult(page_number=9, blocks=(_block("另一页", 9),), engine_id="fake-src"),
        ]

    def fake_text(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [PageResult(page_number=0, blocks=(_block("转换后", 0),), engine_id="fake-text")]

    _install(monkeypatch, "fake-src", {"docx"}, fake_source)
    _install(monkeypatch, "fake-text", {"pdf"}, fake_text)
    monkeypatch.setitem(
        PLUGINS,
        "fake-conv",
        PluginSpec(
            name="fake-conv",
            formats=frozenset({"docx"}),
            license_id="MIT",
            converter=to_pdf,
            output_format="pdf",
        ),
    )
    _install_format(
        monkeypatch,
        "docx",
        (
            Tier(converter="fake-conv", plugins=("fake-src",)),
            Tier(plugins=("fake-text",)),
        ),
    )

    outcome = route(b"PK\x03\x04", "docx")

    metrics = outcome.telemetry["metrics"]
    _check_conservation(metrics)
    assert metrics["blocksDroppedByConverter"] >= 0
    assert metrics["blocksFinal"] == len(outcome.result.content)


# --- 页级预路由执行（ADR-017 P3） -----------------------------------------


def _with_meta(monkeypatch, name: str, formats: set[str], handler, **kwargs) -> None:
    monkeypatch.setitem(
        PLUGINS,
        name,
        PluginSpec(
            name=name,
            formats=frozenset(formats),
            license_id="MIT",
            handler=handler,
            **kwargs,
        ),
    )


def _signals_probe(pages: list[PageSignal]):
    def run(data: bytes, ctx: EngineContext) -> DocumentSignals:
        return DocumentSignals(
            pages=tuple(pages), page_count=len(pages), source="fake:probe"
        )

    return run


def test_plan_reorders_tier0_candidates_and_is_not_degraded(monkeypatch):
    """策略把 fast 排前：走 fast 落地且不算 degraded（NFR-AVL-2）。"""
    calls: list[str] = []

    def heavy(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append("heavy")
        return [PageResult(page_number=0, blocks=(_block("重", 0),), engine_id="heavy")]

    def fast(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append("fast")
        return [PageResult(page_number=0, blocks=(_block("轻", 0),), engine_id="fast")]

    _with_meta(
        monkeypatch,
        "heavy",
        {"pdf"},
        heavy,
        capabilities=frozenset({"layout"}),
        cost_class="heavy",
        probe=_signals_probe([PageSignal(page=0)]),
    )
    _with_meta(
        monkeypatch,
        "fast",
        {"pdf"},
        fast,
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
    )
    _install_format(monkeypatch, "pdf", (Tier(plugins=("heavy", "fast")),))

    outcome = route(b"%PDF-1.7", "pdf")

    assert calls == ["fast"]
    assert [block.text for block in outcome.result.content] == ["轻"]
    assert outcome.result.diagnostics.degraded is False
    decision = outcome.result.extra["engine__decision"]
    assert decision["source"] == "fake:probe"
    assert decision["pages"][0]["candidates"] == ["fast", "heavy"]
    assert decision["pages"][0]["reason"].startswith("policy:")
    page = outcome.telemetry["pages"][0]
    assert page["engine"] == "fast"
    assert page["reason"] == decision["pages"][0]["reason"]


def test_plan_head_failure_falls_back_and_marks_preroute_fallback(monkeypatch):
    """首候选抛错 → 同档下一候选接住，标 degraded/preroute_fallback。"""

    def heavy(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [PageResult(page_number=0, blocks=(_block("重", 0),), engine_id="heavy")]

    def fast(data: bytes, ctx: EngineContext) -> list[PageResult]:
        raise ParseError("corrupt", "轻引擎炸了")

    _with_meta(
        monkeypatch,
        "heavy",
        {"pdf"},
        heavy,
        capabilities=frozenset({"layout"}),
        cost_class="heavy",
        probe=_signals_probe([PageSignal(page=0)]),
    )
    _with_meta(
        monkeypatch,
        "fast",
        {"pdf"},
        fast,
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
    )
    _install_format(monkeypatch, "pdf", (Tier(plugins=("heavy", "fast")),))

    outcome = route(b"%PDF-1.7", "pdf")

    assert [block.text for block in outcome.result.content] == ["重"]
    diag = outcome.result.diagnostics
    assert diag.degraded is True
    assert diag.degraded_reason == "preroute_fallback"
    assert diag.degraded_from == "fast"
    assert diag.degraded_to == "heavy"
    assert outcome.telemetry["pages"][0]["reason"] == "preroute_fallback"
    _check_conservation(outcome.telemetry["metrics"])


def test_plan_empty_head_page_falls_back_to_next_candidate(monkeypatch):
    """首候选返回空页（未 escalate）→ 交给下一候选，不提前升档。"""
    calls: list[str] = []

    def heavy(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append("heavy")
        return [PageResult(page_number=0, blocks=(_block("重", 0),), engine_id="heavy")]

    def fast(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append("fast")
        return [PageResult(page_number=0, blocks=(), engine_id="fast")]

    def ocr(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append("ocr")
        return [PageResult(page_number=0, blocks=(_block("OCR", 0),), engine_id="ocr")]

    _with_meta(
        monkeypatch,
        "heavy",
        {"pdf"},
        heavy,
        capabilities=frozenset({"layout"}),
        cost_class="heavy",
        probe=_signals_probe([PageSignal(page=0)]),
    )
    _with_meta(
        monkeypatch,
        "fast",
        {"pdf"},
        fast,
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
    )
    _with_meta(monkeypatch, "ocr", {"pdf"}, ocr)
    _install_format(
        monkeypatch,
        "pdf",
        (Tier(plugins=("heavy", "fast")), Tier(plugins=("ocr",))),
    )

    outcome = route(b"%PDF-1.7", "pdf")

    assert calls == ["fast", "heavy"]
    assert "ocr" not in calls
    assert outcome.result.diagnostics.degraded is True
    assert outcome.result.diagnostics.degraded_reason == "preroute_fallback"


def test_plan_decision_is_deterministic_and_timing_free(monkeypatch):
    """两次 route 的 engine__decision 逐字节相同，且不含任何耗时字段。"""
    import json

    def heavy(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [PageResult(page_number=0, blocks=(_block("重", 0),), engine_id="heavy")]

    def fast(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [PageResult(page_number=0, blocks=(_block("轻", 0),), engine_id="fast")]

    _with_meta(
        monkeypatch,
        "heavy",
        {"pdf"},
        heavy,
        capabilities=frozenset({"layout"}),
        cost_class="heavy",
        probe=_signals_probe([PageSignal(page=0)]),
    )
    _with_meta(
        monkeypatch,
        "fast",
        {"pdf"},
        fast,
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
    )
    _install_format(monkeypatch, "pdf", (Tier(plugins=("heavy", "fast")),))

    first = route(b"%PDF-1.7", "pdf").result.extra["engine__decision"]
    second = route(b"%PDF-1.7", "pdf").result.extra["engine__decision"]
    dump_first = json.dumps(first, ensure_ascii=False, sort_keys=True)
    assert dump_first == json.dumps(second, ensure_ascii=False, sort_keys=True)
    assert "duration" not in dump_first.lower()
    assert "ms" not in dump_first


def test_plugin_hint_bypasses_plan_and_decision_record(monkeypatch):
    """plugin_hint 锁定单引擎：不做预路由，也不写 engine__decision。"""

    def heavy(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [PageResult(page_number=0, blocks=(_block("重", 0),), engine_id="heavy")]

    def fast(data: bytes, ctx: EngineContext) -> list[PageResult]:
        return [PageResult(page_number=0, blocks=(_block("轻", 0),), engine_id="fast")]

    _with_meta(
        monkeypatch,
        "heavy",
        {"pdf"},
        heavy,
        capabilities=frozenset({"layout"}),
        cost_class="heavy",
        probe=_signals_probe([PageSignal(page=0)]),
    )
    _with_meta(
        monkeypatch,
        "fast",
        {"pdf"},
        fast,
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
    )
    _install_format(monkeypatch, "pdf", (Tier(plugins=("heavy", "fast")),))

    outcome = route(b"%PDF-1.7", "pdf", plugin_hint="heavy")

    assert [block.text for block in outcome.result.content] == ["重"]
    assert "engine__decision" not in outcome.result.extra


def test_injected_plan_runs_on_unpaged_tier0_and_triages_candidates(monkeypatch):
    """注入计划：候选只来自首档；未列页走原档位顺序。"""
    calls: list[tuple[str, tuple[int, ...] | None]] = []

    def heavy(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append(("heavy", ctx.pages))
        return [
            PageResult(page_number=p, blocks=(_block("重", p),), engine_id="heavy")
            for p in (ctx.pages or (0, 1))
        ]

    def fast(data: bytes, ctx: EngineContext) -> list[PageResult]:
        calls.append(("fast", ctx.pages))
        return [
            PageResult(page_number=p, blocks=(_block("轻", p),), engine_id="fast")
            for p in (ctx.pages or (0, 1))
        ]

    _with_meta(monkeypatch, "heavy", {"pdf"}, heavy)
    _with_meta(monkeypatch, "fast", {"pdf"}, fast)
    _install_format(monkeypatch, "pdf", (Tier(plugins=("heavy", "fast")),))
    plan = PreRoutePlan(
        policy_version="test",
        source="fake:probe",
        pages=(
            PagePlan(
                page=0,
                labels=("text",),
                candidates=("fast", "heavy", "ghost"),
                reason="policy:test:signal:text",
            ),
        ),
        page_count=2,
    )

    outcome = route(b"%PDF-1.7", "pdf", plan=plan)

    assert set(calls) == {("heavy", (1,)), ("fast", (0,))}
    assert all("ghost" != name for name, _ in calls)
    assert outcome.result.extra["engine__pages"] == {"0": "fast", "1": "heavy"}
    assert outcome.result.extra["engine__decision"]["pages"][0]["page"] == 0
    _check_conservation(outcome.telemetry["metrics"])
