"""从插件声明推导缺依赖影响面的测试。

推导逻辑的价值在于「自动跟随插件声明」：插件新增或改了
`requires_external`，报告的建议就该跟着变，而不需要另改映射表。
所以这里既测推导结果，也测它读的是插件声明本身。
"""

from __future__ import annotations

from pumice.bench import requirements
from pumice.bench.requirements import MissingRequirement, format_label, missing_requirements


def test_missing_requirement_reports_binary_plugins_and_formats() -> None:
    item = MissingRequirement(
        binary="pdftoppm",
        display="pdftoppm（poppler-utils）",
        remedy="用 render 镜像",
        plugins=["tesseract-pdf"],
        formats=["pdf"],
    )
    data = item.to_dict()
    assert data["binary"] == "pdftoppm"
    assert data["plugins"] == ["tesseract-pdf"]
    assert data["formats"] == ["pdf"]


def test_format_label_lists_formats_or_summarises_many() -> None:
    assert format_label(["pdf", "docx"]) == "pdf、docx"
    assert "等 8 种格式" in format_label([f"f{i}" for i in range(8)])
    assert format_label([]) == "（无关联格式）"


def test_derivation_reads_plugin_requires_external_declarations(monkeypatch) -> None:
    """核心约定：影响面来自插件声明，不是手写映射。"""
    from pumice.plugins.base import PluginSpec
    from pumice.plugins import registry

    spec = PluginSpec(
        name="demo-ocr",
        formats=frozenset({"pdf"}),
        license_id="MIT",
        handler=lambda data, ctx: [],
        requires_external=("totally-missing-binary",),
    )
    monkeypatch.setattr(registry, "CANDIDATES", {"demo-ocr": spec})
    monkeypatch.setattr(registry, "load_modules", lambda: None)

    found = {item.binary: item for item in missing_requirements()}
    assert "totally-missing-binary" in found
    item = found["totally-missing-binary"]
    assert item.plugins == ["demo-ocr"]
    assert item.formats == ["pdf"]


def test_present_binaries_are_not_reported(monkeypatch) -> None:
    from pumice.plugins.base import PluginSpec
    from pumice.plugins import registry

    spec = PluginSpec(
        name="demo-ocr",
        formats=frozenset({"pdf"}),
        license_id="MIT",
        handler=lambda data, ctx: [],
        requires_external=("sh",),
    )
    monkeypatch.setattr(registry, "CANDIDATES", {"demo-ocr": spec})
    monkeypatch.setattr(registry, "load_modules", lambda: None)

    found = {item.binary for item in missing_requirements()}
    assert "sh" not in found


def test_one_binary_shared_by_two_plugins_merges_their_formats(monkeypatch) -> None:
    from pumice.plugins.base import PluginSpec
    from pumice.plugins import registry

    specs = {
        "a": PluginSpec(
            name="a",
            formats=frozenset({"pdf"}),
            license_id="MIT",
            handler=lambda data, ctx: [],
            requires_external=("missing-bin",),
        ),
        "b": PluginSpec(
            name="b",
            formats=frozenset({"docx"}),
            license_id="MIT",
            handler=lambda data, ctx: [],
            requires_external=("missing-bin",),
        ),
    }
    monkeypatch.setattr(registry, "CANDIDATES", specs)
    monkeypatch.setattr(registry, "load_modules", lambda: None)

    found = {item.binary: item for item in missing_requirements()}
    item = found["missing-bin"]
    assert item.plugins == ["a", "b"]
    assert item.formats == ["docx", "pdf"]


def test_known_binaries_carry_a_remedy_pointing_at_the_render_image() -> None:
    guide = requirements._BINARY_GUIDE
    assert "--target render" in guide["pdftoppm"][1]
    assert "--target render" in guide["soffice"][1]
    assert "tesseract-ocr" in guide["tesseract"][1]
