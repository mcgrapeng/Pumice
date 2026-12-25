"""MinerU 4.x 客户端与版本探测的契约测试。

契约来源：`docs/research/23-mineru-4x-contract-verified.md`（上游 tag
`mineru-4.5.1-released` 逐行核 + 用真实 `create_app` 跑请求矩阵）。

**不打真实服务**——4.x 分支至今没有在真实实例上跑过，这里锁的是协议形状与
解析口径，不是端到端行为。

覆盖消费者可见的三件事：

- 探测判据选对分支，且不支持的形态**明确报错**而不是静默当 3.x 试；
- 4.x 载荷只发 7 字段白名单内的字段（多一个即 400）；
- `docvortex.middle` 2.0 的块/文本/表格/坐标解析，以及 ZIP 炸弹防护。
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from pumice.errors import ParseError
from pumice.plugins.mineru_probe import (
    UNKNOWN,
    V3,
    V4_0,
    V4_API_ONLY,
    V4_WRAPPER,
    ProbeResult,
    base_url,
    probe,
    require_supported,
)
from pumice.plugins.mineru_v2 import (
    MIDDLE_JSON_ENTRY,
    _extract_middle_from_zip,
    _inline_text,
    _load_middle,
    _page_blocks,
    _payload,
    _source_transform,
    _table_html,
    _to_source_bbox,
    page_range_of,
)


# ── 探测判据 ───────────────────────────────────────────────────────


def test_base_url_strips_protocol_specific_suffix() -> None:
    """用户可能填完整端点或只填到端口——探测要打的是根路径。"""
    assert base_url("http://127.0.0.1:8000/file_parse") == "http://127.0.0.1:8000"
    assert base_url("http://127.0.0.1:8003/v1/file_parse") == "http://127.0.0.1:8003"
    assert base_url("http://127.0.0.1:8003/") == "http://127.0.0.1:8003"
    assert base_url("http://host/base/v1/file_parse") == "http://host/base"


def test_unknown_falls_back_to_v3() -> None:
    """探测失败默认 3.x——唯一有联调记录的形态，回落不引入新失败模式。"""
    assert require_supported(ProbeResult(UNKNOWN)) == V3
    assert require_supported(ProbeResult(V3)) == V3
    assert require_supported(ProbeResult(V4_WRAPPER)) == V4_WRAPPER


@pytest.mark.parametrize(
    "kind",
    [V4_0, V4_API_ONLY],
)
def test_unsupported_forms_fail_loudly(kind: str) -> None:
    """4.0.x 与 4.1+ api-server 都跑不通——必须明确报，不能静默当 3.x 试。

    4.0.x 的选项走 query、对任何非 `files` 表单字段直接拒；4.1+ api-server
    根本没有同步单文件端点。静默试 3.x 载荷只会给出误导性的 400。
    """
    with pytest.raises(ParseError) as exc:
        require_supported(ProbeResult(kind))
    assert exc.value.code == "unsupported"


# ── 探测判据（httpx.MockTransport 喂响应） ─────────────────────────


def _transport(routes: dict[str, tuple[int, object, dict[str, str]]]):
    """按路径给 (状态码, JSON 体, 额外响应头)；未列出的路径 404。"""
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        entry = routes.get(request.url.path)
        if entry is None:
            return httpx.Response(404, json={"detail": "Not Found"})
        status, body, headers = entry
        return httpx.Response(status, json=body, headers=headers)

    return httpx.MockTransport(handler)


def test_probe_identifies_v3_by_protocol_version() -> None:
    """3.x 的判据是 `protocol_version` 存在——不是 `version` 数值。

    tag 名与 `version.py` 偏移（3.2.3→3.2.2、3.4.5→3.4.4），所以数值不可信。
    """
    result = probe(
        "http://x/file_parse",
        transport=_transport(
            {"/health": (200, {"status": "healthy", "version": "3.2.2", "protocol_version": 2}, {})}
        ),
    )
    assert result.kind == V3
    assert "protocol_version" in result.evidence


def test_probe_identifies_wrapper_by_openapi_title() -> None:
    """file-parse-server 没有健康端点，靠 `info.title == "MinerU File Parse"`。

    它的 OpenAPI **不受** `MINERU_API_ENABLE_FASTAPI_DOCS` 门控，恒 200。
    """
    result = probe(
        "http://x/v1/file_parse",
        transport=_transport(
            {"/openapi.json": (200, {"info": {"title": "MinerU File Parse", "version": "1"}}, {})}
        ),
    )
    assert result.kind == V4_WRAPPER


def test_probe_identifies_wrapper_by_405_allow() -> None:
    """方法探针：`GET /v1/file_parse` → 405 + `Allow: POST` 只可能是 wrapper。

    不读 body、不落盘，无副作用。
    """
    result = probe(
        "http://x/v1/file_parse",
        transport=_transport(
            {"/v1/file_parse": (405, {"detail": "Method Not Allowed"}, {"allow": "POST"})}
        ),
    )
    assert result.kind == V4_WRAPPER
    assert "405" in result.evidence


def test_probe_identifies_v3_by_405_allow() -> None:
    result = probe(
        "http://x/file_parse",
        transport=_transport(
            {"/file_parse": (405, {"detail": "Method Not Allowed"}, {"allow": "POST"})}
        ),
    )
    assert result.kind == V3


def test_probe_keeps_branch_on_503_engine_error() -> None:
    """503 不是「不是 MinerU」——协议已识别、服务不健康，分支不能回落。

    回落到默认分支会让一次本该降级 + 熔断的请求变成误判版本。
    """
    result = probe(
        "http://x/v1/file_parse",
        transport=_transport(
            {"/v1/health": (503, {"error": {"code": "engine_dead", "message": "x"}}, {})}
        ),
    )
    assert result.kind == V4_API_ONLY, "503 引擎错误必须保留 4.x 分支"
    assert "engine_dead" in result.evidence


def test_probe_keeps_v3_on_503_unhealthy() -> None:
    result = probe(
        "http://x/file_parse",
        transport=_transport(
            {"/health": (503, {"status": "unhealthy", "version": "3.4.4", "error": "x"}, {})}
        ),
    )
    assert result.kind == V3
    assert "unhealthy" in result.evidence


def test_probe_treats_401_on_bare_health_as_v4() -> None:
    """带 `--api-key` 的 4.x 上裸 `GET /health` 是 **401** 而非 404。

    鉴权中间件在路由之前（`_PUBLIC_PATHS` 只含 `/v1/health`）——把它当
    「不是 3.x」就对了，不能继续往 3.x 兜底。
    """
    result = probe(
        "http://x/file_parse",
        transport=_transport(
            {"/health": (401, {"error": {"code": "invalid_api_key", "message": "x"}}, {})}
        ),
    )
    assert result.kind == V4_API_ONLY
    assert "invalid_api_key" in result.evidence


def test_probe_identifies_v4_0_by_output_formats_feature() -> None:
    """4.0.x 的 `features` 是 `{webhook, output_formats, sources}`。

    它的 `/v1/file_parse` 走 query 选项——两种分支都跑不通，必须识别出来。
    """
    result = probe(
        "http://x/v1/file_parse",
        transport=_transport(
            {"/v1/health": (200, {"status": "ok", "version": "4.0.12",
                                  "features": {"webhook": True, "output_formats": ["zip"],
                                               "sources": ["upload"]}}, {})}
        ),
    )
    assert result.kind == V4_0


def test_probe_falls_back_to_unknown_when_nothing_matches() -> None:
    """全 404 → `UNKNOWN` → 调用方按 3.x 走（唯一有联调记录的形态）。"""
    result = probe("http://x/file_parse", transport=_transport({}))
    assert result.kind == UNKNOWN


def test_probe_survives_network_failure() -> None:
    """网络不可达不能抛——探测失败不该让解析失败。"""
    import httpx

    def boom(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("连不上")

    result = probe("http://x/file_parse", transport=httpx.MockTransport(boom))
    assert result.kind == UNKNOWN


# ── 载荷：7 字段白名单 ─────────────────────────────────────────────


def test_payload_stays_inside_the_field_allowlist() -> None:
    """上游 `app.py:144` 的白名单是 7 个字段，多一个即 400（`:149-150`）。

    3.x 的 9 个字段（`lang_list` / `backend` / `effort` / `parse_method` /
    `return_middle_json` / `return_md` / `formula_enable` / `table_enable` /
    `image_analysis`）**一个都不能带**——实测整份 3.x 载荷发过去就是 400。
    """
    allowed = {
        "file",
        "request_id",
        "wait_timeout",
        "tier",
        "ocr_mode",
        "page_range",
        "output_formats",
    }
    payload = _payload("1-3")
    assert set(payload) <= allowed, f"越界字段：{set(payload) - allowed}"
    # 3.x 独有的字段一个都不该出现。
    for banned in ("lang_list", "backend", "effort", "parse_method",
                   "return_middle_json", "start_page_id", "end_page_id"):
        assert banned not in payload


def test_payload_omits_page_range_when_not_needed() -> None:
    """页数未知时不传——上游按全部页处理。"""
    assert "page_range" not in _payload(None)


def test_page_range_is_one_based_and_merges_runs() -> None:
    """3.x 是 0 基闭区间，4.x 是 **1 基**字符串且支持离散集合。

    离散集合比 3.x 精确：3.x 只能取 min..max，中间页会被白算。
    """
    assert page_range_of({0}) == "1"
    assert page_range_of({0, 1, 2}) == "1-3"
    # 不连续：3.x 会请求 0..4（含不需要的 3、4），4.x 只请求要的。
    assert page_range_of({0, 1, 2, 4}) == "1-3,5"
    assert page_range_of({0, 2, 4}) == "1,3,5"
    assert page_range_of({4, 2, 0}) == "1,3,5", "输入顺序不该影响输出"
    assert page_range_of(None) is None
    assert page_range_of(set()) is None


# ── ZIP 解包与炸弹防护 ─────────────────────────────────────────────


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buf.getvalue()


def test_extracts_middle_json_from_zip_root() -> None:
    """`middle_json.json` 在**根层、无目录前缀**（`task_outputs.py:31`）。"""
    blob = _zip(
        {
            "markdown.md": b"# heading",
            MIDDLE_JSON_ENTRY: b'{"schema":"docvortex.middle"}',
            "structured_content.json": b"{}",
            "images/page_0_image_0.webp": b"\x00",
            "pagination/plan.json": b"{}",
        }
    )
    assert _extract_middle_from_zip(blob) == b'{"schema":"docvortex.middle"}'


def test_missing_middle_json_entry_is_reported_with_actual_names() -> None:
    """ZIP 里没有 middle_json.json 时要报出实际条目——排障要看得到差异。"""
    blob = _zip({"markdown.md": b"x"})
    with pytest.raises(ParseError) as exc:
        _extract_middle_from_zip(blob)
    assert "markdown.md" in str(exc.value)


def test_zip_bomb_is_blocked_by_declared_size(monkeypatch: pytest.MonkeyPatch) -> None:
    """单条目超限直接拒——不必解压。"""
    monkeypatch.setenv("PUMICE_MINERU_MAX_MIDDLE_JSON_BYTES", "16")
    blob = _zip({MIDDLE_JSON_ENTRY: b"x" * 4096})
    with pytest.raises(ParseError) as exc:
        _extract_middle_from_zip(blob)
    assert "超过上限" in str(exc.value)


def test_total_uncompressed_size_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    """只卡单条目挡不住「塞一万个 1 MB 小条目」——总量也要卡。"""
    monkeypatch.setenv("PUMICE_MINERU_MAX_UNCOMPRESSED_BYTES", "1024")
    monkeypatch.setenv("PUMICE_MINERU_MAX_MIDDLE_JSON_BYTES", str(10 * 1024 * 1024))
    entries = {MIDDLE_JSON_ENTRY: b"{}"}
    entries.update({f"pad_{i}.bin": b"x" * 200 for i in range(20)})
    with pytest.raises(ParseError) as exc:
        _extract_middle_from_zip(_zip(entries))
    assert "解压总量" in str(exc.value)


def test_non_zip_attachment_is_rejected() -> None:
    with pytest.raises(ParseError):
        _extract_middle_from_zip(b"not-a-zip-at-all")


# ── middle JSON 分派 ───────────────────────────────────────────────


def test_load_middle_rejects_wrong_schema_id() -> None:
    """`schema` 必须是 `docvortex.middle`——不是就明确报，不当通用 JSON 解析。"""
    blob = _zip({MIDDLE_JSON_ENTRY: json.dumps({"schema": "pdf_info"}).encode()})
    with pytest.raises(ParseError) as exc:
        _load_middle(blob, "application/zip")
    assert "docvortex.middle" in str(exc.value)


def test_load_middle_rejects_docx_and_html_attachments() -> None:
    """docx / html 附件拿不到 middle JSON——报出来而不是当 JSON 解。

    Pumice 只发 `output_formats=default`（ZIP）；这条防的是上游配置被改。
    """
    for content_type in (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "text/html",
    ):
        with pytest.raises(ParseError) as exc:
            _load_middle(b"whatever", content_type)
        assert exc.value.code == "unsupported"


# ── 块解析 ─────────────────────────────────────────────────────────


def test_inline_text_handles_all_four_span_types() -> None:
    """`InlineSpan` 四种变体：text / equation_inline / code_inline / hyperlink。

    hyperlink 的 `content` 是子 span 列表（结构上禁止嵌套 hyperlink）；
    **url 不进正文**——Pumice 的 `TextBlock` 没有链接字段，塞进去会污染
    RAG 的检索单元。
    """
    spans = [
        {"type": "text", "content": "前", "styles": ["bold"]},
        {"type": "equation_inline", "content": "E=mc²"},
        {"type": "code_inline", "content": "x = 1"},
        {
            "type": "hyperlink",
            "url": "https://example.com",
            "content": [{"type": "text", "content": "链接文字"}],
        },
        {"type": "text", "content": "后"},
    ]
    assert _inline_text(spans) == "前E=mc²x = 1链接文字后"
    assert "example.com" not in _inline_text(spans)


def test_inline_text_tolerates_garbage() -> None:
    """上游数据不可信——非 dict / 非 list / 缺 content 都不能抛。"""
    assert _inline_text("已经是字符串") == "已经是字符串"
    assert _inline_text(None) == ""
    assert _inline_text([None, 1, "x", {"type": "text"}]) == ""


def test_table_html_reads_table_body_content() -> None:
    """表格 HTML 在 `table.content[type=table_body].content`（4.x）。"""
    block = {
        "type": "table",
        "content": [
            {"type": "table_caption", "content": [{"type": "text", "content": "表1"}]},
            {"type": "table_body", "content": "<table><tr><td>A</td></tr></table>"},
            {"type": "table_footnote", "content": []},
        ],
    }
    assert _table_html(block) == "<table><tr><td>A</td></tr></table>"


def test_table_html_wraps_flash_ocr_projected_text() -> None:
    """`table_body.content` 有两种形态：安全 HTML，或 Flash OCR 的空间投影文本。

    后者（`mineru/backend/analysis/pdf/tables.py:1056`）**不是 HTML**——原样塞进
    `TableBlock.html` 会让消费方拿到裸文本却以为有表格结构。包成单格表保住
    「这是表格」这个事实，不假装有结构。
    """
    block = {
        "type": "table",
        "content": [
            {"type": "table_body", "content": "NAME  VALUE\nalpha 1\nbeta  2"},
        ],
    }
    html = _table_html(block)
    assert html.startswith("<table>")
    assert "<td>" in html
    assert "NAME" in html
    # 文本要转义——不能原样塞进 td
    raw = {"type": "table", "content": [{"type": "table_body", "content": "a<b>&c"}]}
    assert "&lt;" in _table_html(raw)
    assert "<b>" not in _table_html(raw)


def test_table_html_passes_through_real_html() -> None:
    """含 `<table` 的就是真 HTML，原样返回。"""
    html = '<table><tr><td rowspan="2">A</td></tr></table>'
    block = {"type": "table", "content": [{"type": "table_body", "content": html}]}
    assert _table_html(block) == html


def test_table_html_returns_empty_when_no_body() -> None:
    assert _table_html({"type": "table", "content": []}) == ""
    assert _table_html({"type": "table"}) == ""
    assert _table_html({"type": "table", "content": [{"type": "table_caption"}]}) == ""


def test_page_blocks_maps_types_and_headings() -> None:
    """页只有 `page_idx` + `blocks`（`additionalProperties: false`）。

    标题靠块类型表达（`doc_title` → 1 / `paragraph_title` → 2），4.x 没有
    数值 `heading_level`。
    """
    page = {
        "page_idx": 0,
        "blocks": [
            {"type": "doc_title", "index": 0, "bbox": [0, 0, 1, 0.1],
             "content": [{"type": "text", "content": "文档标题"}]},
            {"type": "text", "index": 1, "bbox": [0, 0.2, 1, 0.3],
             "content": [{"type": "text", "content": "正文一段"}]},
            {"type": "header", "index": 2, "bbox": [0, 0, 1, 0.05],
             "content": [{"type": "text", "content": "页眉"}]},
            {"type": "image", "index": 3, "bbox": [0, 0.4, 1, 0.6], "content": []},
        ],
    }
    blocks = _page_blocks(page, 0, None)
    assert [b.type for b in blocks] == ["text", "text", "text"], (
        "image 块不产出（需要图片字节）"
    )
    texts = [b for b in blocks if b.type == "text"]
    assert texts[0].heading_level == 1
    assert texts[1].heading_level is None
    # char 偏移连续（utf16 口径）
    assert texts[0].char_start == 0
    assert texts[1].char_start == texts[0].char_end + 1


def test_content_origin_is_filled_from_4x_block_type() -> None:
    """4.x 的 16 个块类型天然对应 `ContentOrigin` 槽位——这是 4.x 比 3.x 强的地方。

    3.x 只有自由 `type` 字符串，来源槽位（页眉/页脚/脚注/代码/列表）都要靠猜；
    4.x 的 discriminator 直接就是槽位。`content_origin` 是 RAG chunk 切分与
    「跳过导航区」的基本判据（ADR-003 核心字段），填错会让消费方漏掉或误判。
    """
    page = {
        "page_idx": 0,
        "blocks": [
            {"type": "header", "index": 0, "content": [{"type": "text", "content": "页眉"}]},
            {"type": "footer", "index": 1, "content": [{"type": "text", "content": "页脚"}]},
            {"type": "page_footnote", "index": 2, "content": [{"type": "text", "content": "脚注"}]},
            {"type": "code", "index": 3, "content": [{"type": "text", "content": "x = 1"}]},
            {"type": "list", "index": 4, "content": [{"type": "text", "content": "列表项"}]},
            {"type": "doc_title", "index": 5, "content": [{"type": "text", "content": "标题"}]},
            {"type": "text", "index": 6, "content": [{"type": "text", "content": "正文"}]},
        ],
    }
    blocks = [b for b in _page_blocks(page, 0, None) if b.type == "text"]
    origins = [b.content_origin for b in blocks]
    assert origins == ["header", "footer", "footnote", "code", "list", "title", "body"]


def test_page_blocks_skips_empty_and_malformed() -> None:
    page = {
        "page_idx": 0,
        "blocks": [
            None,
            "不是 dict",
            {"type": 123},
            {"type": "text", "content": []},
            {"type": "text", "content": [{"type": "text", "content": "  "}]},
            {"type": "text", "content": [{"type": "text", "content": "真内容"}]},
        ],
    }
    blocks = _page_blocks(page, 0, None)
    assert len(blocks) == 1
    assert blocks[0].type == "text"
    assert blocks[0].text == "真内容"


# ── 页面矫正：坐标回原文 ───────────────────────────────────────────


def test_source_transform_lookup_by_zero_based_page_idx() -> None:
    """`extensions.mineru_source_transforms[str(page_idx)]`；缺页沿用原坐标。"""
    extensions = {"mineru_source_transforms": {"0": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}}
    identity = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    assert _source_transform(extensions, 0) == identity
    assert _source_transform(extensions, 1) is None, "缺页返回 None"
    assert _source_transform(None, 0) is None
    assert _source_transform({}, 0) is None
    assert _source_transform({"mineru_source_transforms": {"0": [[1, 0]]}}, 0) is None


def test_to_source_bbox_projects_four_corners() -> None:
    """四角点左乘矩阵 → 取外接框（口径照抄 `source_geometry.py:32-48`）。"""
    # 平移：x + 0.1
    shift = [[1.0, 0.0, 0.1], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    assert _to_source_bbox([0.0, 0.0, 0.5, 0.5], shift) == pytest.approx(
        [0.1, 0.0, 0.6, 0.5]
    )
    # 缩放：x × 2
    scale = [[2.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    assert _to_source_bbox([0.1, 0.0, 0.4, 0.5], scale) == pytest.approx(
        [0.2, 0.0, 0.8, 0.5]
    )
    # 没有矩阵：原样返回
    assert _to_source_bbox([0.1, 0.2, 0.3, 0.4], None) == [0.1, 0.2, 0.3, 0.4]


def test_degenerate_projection_drops_the_box() -> None:
    """第三分量 ≤ 1e-6（投影到无穷远）时**丢弃框**，不退回原坐标。

    上游 `source_geometry.py:32-48` 是 `z <= 1e-6 → return None`。退回原坐标
    会在原文上画出一个错位的框——比没有框更糟。
    """
    degenerate = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]]
    assert _to_source_bbox([0.1, 0.2, 0.3, 0.4], degenerate) is None

    # z 略高于阈值但仍很小：同样丢弃
    tiny = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1e-9]]
    assert _to_source_bbox([0.1, 0.2, 0.3, 0.4], tiny) is None


def test_projection_result_is_clamped_to_unit_square() -> None:
    """投影后出 `[0,1]` 的部分裁掉——上游第 3 步。"""
    shift = [[1.0, 0.0, 0.8], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    # x1 = 0.5 + 0.8 = 1.3 → 裁到 1.0
    assert _to_source_bbox([0.0, 0.0, 0.5, 0.5], shift) == pytest.approx(
        [0.8, 0.0, 1.0, 0.5]
    )


def test_projection_with_no_area_returns_none() -> None:
    """投影后 `left >= right` 或 `top >= bottom`（白边/无效投影）→ `None`。"""
    # 把整个框推到 [0,1] 之外：裁完面积为 0
    push_out = [[1.0, 0.0, 2.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    assert _to_source_bbox([0.0, 0.0, 0.5, 0.5], push_out) is None


def test_bbox_is_clamped_after_projection() -> None:
    """投影后可能出 `[0,1]`——`clamp_bbox` 兜住（上游同口径）。"""
    page = {
        "page_idx": 0,
        "blocks": [
            {"type": "text", "index": 0, "bbox": [0.0, 0.0, 0.5, 0.5],
             "content": [{"type": "text", "content": "内容"}]},
        ],
    }
    # 把 x 平移 0.8：0.5 + 0.8 = 1.3 → 必须裁到 1.0
    shift = [[1.0, 0.0, 0.8], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    block = _page_blocks(page, 0, shift)[0]
    assert block.bbox is not None
    assert block.bbox.x1 <= 1.0
    assert block.bbox.x0 >= 0.0


def test_block_without_valid_projection_has_no_bbox() -> None:
    """投影无效的块不产出 bbox——宁可没有框，也不要退化框。"""
    page = {
        "page_idx": 0,
        "blocks": [
            {"type": "text", "index": 0, "bbox": [0.0, 0.0, 0.5, 0.5],
             "content": [{"type": "text", "content": "内容"}]},
        ],
    }
    degenerate = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]]
    block = _page_blocks(page, 0, degenerate)[0]
    assert block.bbox is None, "退化投影不该产出 bbox"
