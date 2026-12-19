"""MinerU 插件回归。

MinerU 是复用客户既有部署的外部服务插件。测试覆盖：协议契约、响应结构
解析、页码映射、准入规则。

**不打真实服务**——测试不能依赖客户环境的 MinerU 实例。真机联调走
`tests/test_mineru_live.py`（默认跳过）。
"""

from __future__ import annotations

import json

import pytest

from pumice.admission import load_whitelist
from pumice.errors import ParseError
from pumice.external_service import ENV_MINERU_URL
from pumice.plugins.mineru import (
    _block_text,
    _data,
    _extract_middle_json,
    _load_middle_json,
    _normalize_page_number,
    _page_span,
    _table_html,
)


def _middle(pages: list[dict]) -> str:
    return json.dumps({"pdf_info": pages})


def test_protocol_uses_lang_list_array():
    """实测契约：`lang_list` 是数组，不是逗号分隔字符串。"""
    payload = _data()
    assert isinstance(payload["lang_list"], list)
    assert payload["lang_list"] == ["ch"]


def test_protocol_requests_middle_json():
    """`return_middle_json` 默认 False——不开就拿不到结构化版面结果。"""
    assert _data()["return_middle_json"] is True


def test_protocol_page_span_uses_zero_based_ids():
    payload = _data((2, 7))
    assert payload["start_page_id"] == 2
    assert payload["end_page_id"] == 7


def test_protocol_omits_page_span_when_not_given():
    payload = _data()
    assert "start_page_id" not in payload
    assert "end_page_id" not in payload


def test_extract_middle_json_from_results_by_stem():
    """响应形态：results[文件stem] → {md_content, middle_json}。"""
    payload = {
        "task_id": "abc",
        "status": "completed",
        "results": {"input": {"md_content": "x", "middle_json": _middle([])}},
    }
    assert _extract_middle_json(payload) is not None


def test_extract_middle_json_accepts_top_level_form():
    """兼容顶层直挂 middle_json 的形态。"""
    payload = {"middle_json": _middle([])}
    assert _extract_middle_json(payload) is not None


def test_extract_middle_json_returns_none_when_absent():
    assert _extract_middle_json({"status": "completed", "results": {}}) is None


def test_load_middle_json_parses_string_payload():
    parsed = _load_middle_json({"middle_json": _middle([{"page_idx": 0}])})
    assert "pdf_info" in parsed


def test_load_middle_json_rejects_oversized_payload(monkeypatch):
    """NFR-LIM-11：middle_json 超上限就放弃，不能让 json.loads 击穿内存。"""
    monkeypatch.setenv("PUMICE_MINERU_MAX_MIDDLE_JSON_BYTES", "100")
    with pytest.raises(ParseError) as excinfo:
        _load_middle_json({"middle_json": _middle([{"x": "y" * 500}])})
    assert excinfo.value.code == "corrupt"
    assert "超过上限" in excinfo.value.message


def test_load_middle_json_rejects_missing_field():
    with pytest.raises(ParseError) as excinfo:
        _load_middle_json({"status": "completed"})
    assert "缺少 middle_json" in excinfo.value.message


def test_load_middle_json_rejects_invalid_json():
    with pytest.raises(ParseError) as excinfo:
        _load_middle_json({"middle_json": "{not json"})
    assert "解析失败" in excinfo.value.message


def test_block_text_reads_spans_content():
    """实测这个版本的文本在 lines[].spans[].content，没有 text 字段。"""
    block = {
        "type": "text",
        "lines": [{"spans": [{"type": "text", "content": "识别出的文字"}]}],
    }
    assert _block_text(block) == "识别出的文字"


def test_block_text_reads_plain_text_field():
    assert _block_text({"text": "直接文本"}) == "直接文本"


def test_block_text_reads_line_text_field():
    assert _block_text({"lines": [{"text": "行文本"}]}) == "行文本"


def test_block_text_returns_empty_for_empty_block():
    assert _block_text({"type": "image"}) == ""


def test_table_html_prefers_html_field():
    assert _table_html({"html": "<table><tr><td>x</td></tr></table>"}) == (
        "<table><tr><td>x</td></tr></table>"
    )


def test_table_html_builds_from_csv():
    html = _table_html({"csv": "A,B\n1,2"})
    assert html.startswith("<table>")
    assert "<th>A</th>" in html
    assert "<td>1</td>" in html


def test_table_html_escapes_cell_content():
    html = _table_html({"csv": "<script>x</script>,b"})
    assert "&lt;script&gt;" in html
    assert "<script>" not in html


def test_table_html_returns_empty_without_table_data():
    assert _table_html({"type": "text"}) == ""


def test_normalize_page_number_prefers_page_idx():
    """page_idx 是原始 0-based 页号；列表下标在 page_ranges 下不可信。"""
    assert _normalize_page_number({"page_idx": 7}, fallback=0) == 7


def test_normalize_page_number_falls_back_to_index():
    assert _normalize_page_number({}, fallback=3) == 3


def test_normalize_page_number_rejects_bool():
    """True 是 int 的子类——必须显式排除，否则当成页号 1。"""
    assert _normalize_page_number({"page_idx": True}, fallback=2) == 2


def test_normalize_page_number_accepts_numeric_string():
    assert _normalize_page_number({"page_idx": "5"}, fallback=0) == 5


def test_normalize_page_number_rejects_invalid_string():
    assert _normalize_page_number({"page_idx": "abc"}, fallback=4) == 4


def test_page_span_returns_min_max():
    assert _page_span({5, 2, 9}) == (2, 9)


def test_page_span_returns_none_without_targets():
    assert _page_span(None) is None
    assert _page_span(set()) is None


def test_mineru_is_not_registered_without_service_url(monkeypatch):
    """没配服务地址时不加载——否则每次解析都留一条噪音 warning。"""
    from pumice.plugins.registry import PLUGINS, REJECTED, load_modules

    monkeypatch.delenv(ENV_MINERU_URL, raising=False)
    load_modules()
    assert "mineru" not in PLUGINS
    assert ENV_MINERU_URL in REJECTED["mineru"]


def test_mineru_loads_when_service_url_configured(monkeypatch):
    from pumice.plugins.registry import PLUGINS, load_modules

    monkeypatch.setenv(ENV_MINERU_URL, "http://127.0.0.1:8015/file_parse")
    load_modules()
    assert "mineru" in PLUGINS


def test_mineru_declares_no_egress():
    """只连本机服务，不出网——气隙模式下也要能加载。"""
    from pumice.plugins.registry import PLUGINS, load_modules

    load_modules()
    spec = PLUGINS.get("mineru")
    if spec is not None:
        assert spec.egress == ()
        assert spec.local_service


def test_mineru_does_not_import_agpl_libraries():
    """AGPL 边界：插件只依赖 httpx，不 import PyMuPDF/MinerU 本身。

    闭包里的 PyMuPDF（AGPL-3.0 OR Artifex Commercial）必须整个留在服务端，
    否则会传染到客户交付的私有化镜像。
    """
    import ast
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "pumice"
        / "plugins"
        / "mineru.py"
    )
    tree = ast.parse(source.read_text(encoding="utf-8"))
    banned = {"fitz", "pymupdf", "mineru", "magic_pdf"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in banned
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".")[0]
            assert module not in banned


def test_mineru_needs_no_license_exception():
    """MinerU 不走许可例外通道。

    Pumice 侧只是个 HTTP 客户端（MIT），服务端依赖闭包里的 AGPL 整个留在
    服务端。所以白名单的 components / exception 里都不该出现 mineru——
    出现了反而说明有人在 pip install 它，那才是许可问题。
    """
    whitelist = load_whitelist()
    assert "mineru" not in whitelist.components
    assert "mineru" not in whitelist.exception


def test_mineru_plugin_license_is_permissive():
    """插件声明的 license_id 必须在默认许可集合内。"""
    from pumice.plugins.registry import PLUGINS, load_modules

    load_modules()
    spec = PLUGINS.get("mineru")
    if spec is not None:
        assert spec.license_id in load_whitelist().default_licenses


def test_mineru_is_registered_as_external_service():
    """外部服务插件在白名单里有自己的登记段。"""
    whitelist = load_whitelist()
    assert "mineru" in whitelist.external_services
    entry = whitelist.external_services["mineru"]
    assert entry["service_url_env"] == ENV_MINERU_URL
    assert entry["license_id"] == "MIT"


def test_external_service_rule_comes_from_whitelist(monkeypatch):
    """准入规则从白名单读，不在代码里硬编码插件名。"""
    from pumice.external_service import required_env_for

    whitelist = load_whitelist()
    assert required_env_for("mineru", whitelist) == ENV_MINERU_URL
    assert required_env_for("不存在的插件", whitelist) is None
