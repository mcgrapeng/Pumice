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
from pumice.router import route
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
