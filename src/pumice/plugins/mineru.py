"""MinerU 插件：复用客户既有的 MinerU 部署做深度解析。

MinerU 是 file-parser-api 已经在用的深度解析引擎，客户环境里通常已经有一份
长期运行的服务。Pumice 侧只做 HTTP 客户端，**不 import 任何 MinerU 代码**——
服务端的许可风险整个留在服务侧。

这一点是硬约束，但**理由随版本变了**（2026-12-25 上游核验，见
`docs/research/23-mineru-4x-contract-verified.md` 第 14 条）：

- **1.x**（`magic-pdf 1.3.12`）：依赖闭包含 `PyMuPDF<1.25.0,>=1.24.9`
  （AGPL-3.0 OR Artifex Commercial）。
- **2.x**：AGPL 面换成 `pipeline` extra 的 `ultralytics` + `doclayout_yolo`。
- **3.2.3 / 3.4.5 / 4.5.1**：PyMuPDF / doclayout_yolo / ultralytics 三者
  **均 0 命中**（4.5.1 传递闭包走完 104 个包）。4.5 的权重是 Apache-2.0 的
  `MinerU-4.5_models_torch/onnx`。

所以「不 import 服务端代码」今天主要是**架构纪律**（引擎可插拔、进程边界、
私有化镜像不含对方模型），不再是躲 AGPL 的必要条件——但纪律本身不变。

## 两种协议

`mineru.py`（本文件）是 **3.x** 客户端；**4.x** 在 `mineru_v2.py`。两者由
`mineru_probe.py` 的探测结果二选一（探测失败默认 3.x）。

3.x 形态（实测 openapi.json，**要求服务端 ≥ 3.3.0**）：

    POST {base}/file_parse
      files: {"files": (filename, content, mime)}
      data:  {"lang_list": [...], "backend": ..., "effort": ..., ...}

    响应: {"results": {"<stem>": {"middle_json": "<JSON 字符串>"}}}

`middle_json` 是**字符串**，里面是 `pdf_info` → 每页 → `para_blocks` /
`preproc_blocks` / `page_size` / `page_idx`。

4.x 形态（`mineru-kit file-parse-server`，4.1+）：

    POST {base}/v1/file_parse
      files: {"file": (filename, content, mime)}   ← 单数，7 字段白名单
      响应: application/zip（根层 middle_json.json，docvortex.middle 2.0 对象）

三条工程约束（两种协议都适用）：

1. **响应体有上限**。千页复杂文档的 middle JSON 可达 200 MB+，直接
   `json.loads` 的内存峰值是字符串的 3–5 倍，单请求就能击穿 NFR-LIM-11 的
   2 GB。解析前先按字节数卡住，超限就当这一页没解析出来（partial 优于
   failure）。4.x 还要额外防 ZIP 炸弹（解压前后双卡）。
2. **不吞掉服务不可用**。连不上是部署问题不是文档问题，要和解析失败区分开。
3. **超时留足余量**。MinerU 的 vLLM 后端冷启动要 90–120 s，超时必须宽于
   那个量级，否则首请求必挂。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from pumice.errors import ParseError
from pumice.external_service import ENV_MINERU_URL
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import PARSED_BLOCKS_FIELDS, attach_basis, clamp_bbox
from pumice.plugins.mineru_probe import V4_WRAPPER, ProbeResult, probe, require_supported
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import BBox, TableBlock, TextBlock

logger = logging.getLogger("pumice.mineru")

# 服务基址。留空则插件不加载（准入期就拒）。
ENV_SERVICE_URL = ENV_MINERU_URL

# 协议参数默认值。可用 PUMICE_MINERU_* 环境变量逐项覆盖。
ENV_LANGUAGE = "PUMICE_MINERU_LANGUAGE"
ENV_EFFORT = "PUMICE_MINERU_EFFORT"
ENV_BACKEND = "PUMICE_MINERU_BACKEND"
ENV_PARSE_METHOD = "PUMICE_MINERU_PARSE_METHOD"

DEFAULT_SERVICE_URL = "http://127.0.0.1:8000/file_parse"
DEFAULT_LANGUAGE = "ch"
# effort 默认 high（实测依据）：**MinerU 3.3.0 起**才有 effort 参数，分
# medium / high 两档（3.3.0 `mineru/cli/backend_options.py`：
# `HYBRID_EFFORT_CHOICES = ("medium", "high")`，low 会被 `validate_effort`
# 拒）。实测同一批样本——
#   pdf_table（两列三行稀疏表）：medium 只认出 "VALUE"（丢掉 NAME/alpha/beta），
#     high 才给出完整 `<table><tr><td>NAME</td>...`；
#   pdf_cross_page_table（40 行）：medium 缺首尾行，high 完整；
#   pdf_columns / pdf_blank_page：两者等价。
# 代价是 high 慢约 1.3–1.6 倍（+200~570 ms/份，实测），换来表格结构与
# 边界行的正确——那是 RAG 保真度的主要收益点。
#
# **版本归属已核（2026-12-25，上游 raw 源码）**：`effort` 与 `hybrid-engine`
# 在 `mineru-3.2.3-released` 的 `cli/fast_api.py` 里 **0 命中**，3.2.3 也没有
# `cli/backend_options.py`（404），它的 `AsyncParseTask` 12 个字段里没有 effort。
# 3.2.3 的 `version.py` 写 `3.2.2`。所以本文件的默认载荷**要求服务端 ≥ 3.3.0**。
DEFAULT_EFFORT = "high"
# 同样是 3.3.0 才有的名字（`BACKEND_HYBRID_ENGINE = "hybrid-engine"`）。
# 3.2.3 只分发 `backend == "pipeline"`，其余走 `Unknown backend type` 分支。
DEFAULT_BACKEND = "hybrid-engine"
DEFAULT_PARSE_METHOD = "auto"

# 超时。MinerU 的 vLLM 后端冷启动实测 90–120 s。
DEFAULT_TIMEOUT_S = 300.0

# middle_json 解析前的字节上限。超出就放弃这一页（partial 优于 failure）。
DEFAULT_MAX_MIDDLE_JSON_BYTES = 50 * 1024 * 1024

SUPPORTED_FORMATS = frozenset({"pdf"})


def _service_url() -> str:
    return os.environ.get(ENV_SERVICE_URL, "").strip() or DEFAULT_SERVICE_URL


def _timeout() -> float:
    raw = os.environ.get("PUMICE_MINERU_TIMEOUT", "").strip()
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT_S
    return value if value > 0 else DEFAULT_TIMEOUT_S


def _max_middle_json_bytes() -> int:
    raw = os.environ.get("PUMICE_MINERU_MAX_MIDDLE_JSON_BYTES", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_MIDDLE_JSON_BYTES
    return value if value > 0 else DEFAULT_MAX_MIDDLE_JSON_BYTES


def _data(page_span: tuple[int, int] | None = None) -> dict[str, Any]:
    """协议参数。

    契约来自 MinerU 3.3.0+ 的 `POST /file_parse`（`lang_list` / `backend` /
    `effort` / `parse_method` / `return_middle_json` / `start_page_id` /
    `end_page_id`）。3.2.3 的端点同名、多数字段同名，但没有 `effort`，且
    `backend` 只认 `pipeline`——所以这份载荷**不能**对 3.2.3 发。

    `lang_list` 是**数组**；`return_middle_json` 默认 False——不开就拿不到
    结构化版面结果，必须显式打开。
    """
    languages = [
        part.strip()
        for part in os.environ.get(ENV_LANGUAGE, DEFAULT_LANGUAGE).split(",")
        if part.strip()
    ]
    payload: dict[str, Any] = {
        "lang_list": languages,
        "backend": os.environ.get(ENV_BACKEND, DEFAULT_BACKEND),
        "effort": os.environ.get(ENV_EFFORT, DEFAULT_EFFORT),
        "parse_method": os.environ.get(ENV_PARSE_METHOD, DEFAULT_PARSE_METHOD),
        "return_middle_json": True,
        "return_md": False,
        "formula_enable": True,
        "table_enable": True,
        "image_analysis": False,
    }
    if page_span is not None:
        start, end = page_span
        # start_page_id / end_page_id 是 0-based 且 end 为闭区间。
        payload["start_page_id"] = start
        payload["end_page_id"] = end
    return payload


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _post_file(
    data: bytes, file_name: str, mime: str, page_span: tuple[int, int] | None = None
) -> dict[str, Any]:
    """上传文件，拿回 MinerU 的结果字典。"""
    import httpx

    url = _service_url()
    try:
        response = httpx.post(
            url,
            files={"files": (file_name, data, mime)},
            data=_data(page_span),
            timeout=_timeout(),
            trust_env=False,
            follow_redirects=False,
        )
    except httpx.TimeoutException as exc:
        raise ParseError("unsupported", "MinerU 服务超时") from exc
    except httpx.HTTPError as exc:
        # 连不上是部署问题，不是文档问题——用 unsupported 让路由降级到下一档。
        raise ParseError("unsupported", "MinerU 服务不可用") from exc

    if response.status_code >= 400:
        raise ParseError(
            "corrupt", f"MinerU 服务返回错误 {response.status_code}"
        )
    try:
        return response.json()
    except ValueError as exc:
        raise ParseError("corrupt", "MinerU 服务返回的不是合法 JSON") from exc


def _extract_middle_json(result: dict[str, Any]) -> str | None:
    """从响应里找出 middle_json 字符串。

    实测响应形态（MinerU 3.2.3 `POST /file_parse`）：

        {"task_id": ..., "status": "completed", "results": {"<文件stem>": {
             "md_content": "...", "middle_json": "<JSON 字符串>"}}}

    `results` 是按**文件 stem** 建的字典；`middle_json` 是**字符串**，里面
    才是 `pdf_info`。注意 `results` 的键是 stem（去扩展名），不是原始
    文件名——所以只能按值类型找，不能按键名猜。
    """
    results = result.get("results")
    if isinstance(results, dict):
        for entry in results.values():
            if not isinstance(entry, dict):
                continue
            raw = entry.get("middle_json")
            if isinstance(raw, (str, bytes, bytearray)):
                return raw
    # 兼容直接把 middle_json 放在顶层的形态。
    raw = result.get("middle_json")
    if isinstance(raw, (str, bytes, bytearray)):
        return raw
    return None


def _load_middle_json(result: dict[str, Any]) -> dict[str, Any]:
    """取出并解析 middle_json。

    MinerU 把 middle_json 作为**字符串**返回。超限时放弃解析（partial 优于
    failure）——file-parser-api 实测千页文档可达 200 MB，json.loads 的峰值
    内存是字符串的 3–5 倍。
    """
    raw = _extract_middle_json(result)
    if raw is None:
        raise ParseError("corrupt", "MinerU 响应缺少 middle_json")
    if isinstance(raw, (bytes, bytearray)):
        size = len(raw)
    elif isinstance(raw, str):
        size = len(raw.encode("utf-8"))
    else:
        raise ParseError("corrupt", "MinerU 的 middle_json 类型不对")
    if size > _max_middle_json_bytes():
        raise ParseError(
            "corrupt",
            f"MinerU 的 middle_json 超过上限（{size} > {_max_middle_json_bytes()} 字节）",
        )
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ParseError("corrupt", "MinerU 的 middle_json 解析失败") from exc
    if not isinstance(parsed, dict):
        raise ParseError("corrupt", "MinerU 的 middle_json 不是对象")
    return parsed


def _iter_spans(block: dict[str, Any]) -> list[dict[str, Any]]:
    """把块里所有 span 收集出来。

    MinerU 的块有三层嵌套（实测 3.2.3 兼容层）：
        block → lines[] → spans[]

    而「块」本身还有一层容器：`{type: "table", blocks: [{type: "table_body",
    lines: [...]}]}`。所以文本与表格 HTML 都要下钻到 span 层才能拿到。
    """
    spans: list[dict[str, Any]] = []
    for line in _iter_lines(block):
        for span in line.get("spans") or ():
            if isinstance(span, dict):
                spans.append(span)
    return spans


def _iter_lines(block: dict[str, Any]) -> list[dict[str, Any]]:
    """收集块里的所有 line（含嵌套容器里的）。"""
    lines: list[dict[str, Any]] = []
    own = block.get("lines")
    if isinstance(own, list):
        lines.extend(line for line in own if isinstance(line, dict))
    nested = block.get("blocks")
    if isinstance(nested, list):
        for child in nested:
            if isinstance(child, dict):
                lines.extend(_iter_lines(child))
    return lines


def _block_text(block: dict[str, Any]) -> str:
    """取块文本。

    文本在 `lines[].spans[].content` 里（实测这个版本没有 block 级 `text`
    字段）。有的版本直接在 block 上给 `text`——两种都要认。
    """
    text = block.get("text")
    if isinstance(text, str) and text.strip():
        return text.strip()
    parts: list[str] = []
    for line in _iter_lines(block):
        line_text = line.get("text")
        if isinstance(line_text, str) and line_text.strip():
            parts.append(line_text.strip())
            continue
        span_text = "".join(
            str(span.get("content", ""))
            for span in line.get("spans") or ()
            if isinstance(span, dict) and span.get("content")
        )
        if span_text.strip():
            parts.append(span_text.strip())
    joined = "\n".join(parts)
    return joined if joined.strip() else ""


def _table_html(block: dict[str, Any]) -> str:
    """表格块转 HTML。

    三处可能有表格数据（按可靠性排序）：
    1. `lines[].spans[].html` —— 实测这个版本的常态，span 的 `type` 是 `table`；
    2. block 自身的 `html` 字段；
    3. block 自身的 `csv` 字段（按行转义后拼 table）。

    CSV 是最后兜底：表头行用 `th`，其余用 `td`。
    """
    for span in _iter_spans(block):
        html = span.get("html")
        if isinstance(html, str) and html.strip():
            return html.strip()
    html = block.get("html")
    if isinstance(html, str) and html.strip():
        return html.strip()
    csv = block.get("csv")
    if not isinstance(csv, str) or not csv.strip():
        return ""
    rows = [row for row in csv.splitlines() if row.strip()]
    if not rows:
        return ""
    body = []
    for index, row in enumerate(rows):
        cells = [cell.strip() for cell in row.split(",")]
        tag = "th" if index == 0 else "td"
        body.append(
            "<tr>" + "".join(f"<{tag}>{_escape(cell)}</{tag}>" for cell in cells) + "</tr>"
        )
    return "<table>" + "".join(body) + "</table>"


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _page_size(page: dict[str, Any]) -> tuple[float, float] | None:
    """取页面尺寸（PDF 点）。MinerU 给的是 `[宽, 高]`。

    实测这个版本给的是绝对点值（A4 = `[595, 841]`），与 pdfplumber 读到的
    595.28×841.89 一致——同一套 PDF 坐标系。
    """
    raw = page.get("page_size")
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        return None
    try:
        width, height = float(raw[0]), float(raw[1])
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height


def _block_bbox(
    block: dict[str, Any], page_size: tuple[float, float] | None
) -> BBox | None:
    """取块的坐标并归一化到 0..1。

    MinerU 的 bbox 是 `[x0, y0, x1, y1]` **绝对点值**，原点左上（实测：
    "NAME" 文字在 x=80/top=111，bbox 是 `[77, 108, 257, 169]`，正确包住）。

    Middle JSON Schema 2.0 规定 PDF 路径给的是 `[0,1]` 归一化 bbox，
    但实测这个 3.2.3 实例给的是绝对点值——**两种都要认**：按页面尺寸判断，
    数值大于 1 就是绝对值。

    归一化后与 Pumice 的 `BBox`（0..1 左上原点）天然对齐，无需坐标翻转。
    """
    raw = block.get("bbox")
    if not isinstance(raw, (list, tuple)) or len(raw) < 4:
        return None
    try:
        x0, y0, x1, y1 = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
    except (TypeError, ValueError):
        return None

    if page_size is not None:
        width, height = page_size
        # 绝对点值 → 归一化。已归一化的（值都在 0..1）除完还是原值。
        if max(x0, y0, x1, y1) > 1.0:
            x0, x1 = x0 / width, x1 / width
            y0, y1 = y0 / height, y1 / height
    return clamp_bbox(x0, y0, x1, y1)


def _page_blocks(
    page: dict[str, Any], page_number: int
) -> tuple[TextBlock | TableBlock, ...]:
    """把一页的 MinerU 块转成 Pumice 的内容块。

    实测这个版本（3.2.3 兼容层）的块分布在两处：`para_blocks` 与
    `preproc_blocks`——**同一份内容会出现两次**（一次在「已排版的块」里，
    一次在「预处理块」里）。所以要去重，不能两个列表都收。

    分类靠块的 `type`：
    - `type == "table"` → `TableBlock`（表格主形式是 HTML，ADR-003）
    - 其他 → `TextBlock`

    表格不混进文本流——RAG 消费方要能区分段落与表格。

    坐标：块自带 `bbox`（绝对点值），带页面尺寸归一化后填进 `BBox`——
    这是「解析结果 ↔ 原文」对照的原料（见
    docs/research/12-visualization-and-architecture-benchmark.md）。
    """
    blocks: list[TextBlock | TableBlock] = []
    offset = 0
    # 推进 offset 的文本序列——每页独立基底（offset 在本函数内重置）。
    span_texts: list[str] = []
    seen_tables: set[str] = set()
    page_size = _page_size(page)

    def collect(source: str) -> None:
        nonlocal offset
        for block in page.get(source) or ():
            if not isinstance(block, dict):
                continue
            bbox = _block_bbox(block, page_size)
            if block.get("type") == "table":
                html = _table_html(block)
                if not html or html in seen_tables:
                    continue
                seen_tables.add(html)
                blocks.append(
                    TableBlock(page_number=page_number, html=html, bbox=bbox)
                )
                continue
            text = _block_text(block)
            if not text:
                continue
            blocks.append(
                TextBlock(
                    page_number=page_number,
                    page_label=str(page_number + 1),
                    text=text,
                    char_start=offset,
                    char_end=offset + _utf16_len(text),
                    **PARSED_BLOCKS_FIELDS,
                    bbox=bbox,
                )
            )
            span_texts.append(text)
            offset += _utf16_len(text) + 1

    # 先收 para_blocks（已排版的块优先），再收 preproc_blocks 补漏。
    collect("para_blocks")
    collect("preproc_blocks")
    return attach_basis(blocks, span_texts)


def _normalize_page_number(page: dict[str, Any], fallback: int) -> int:
    """取 MinerU 的页码。

    必须用 `page_idx` 而不是列表下标：MinerU 支持按 `page_ranges` 只解析
    指定页，此时 `pdf_info` 的列表下标与原始页号不对应。`page_idx` 是
    0-based 的原始页号（file-parser-api 实测并固化的口径）。
    """
    raw = page.get("page_idx")
    if isinstance(raw, bool) or raw is None:
        return fallback
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError:
            return fallback
    return fallback


def _page_span(targets: set[int] | None) -> tuple[int, int] | None:
    """把要解析的页号转成 MinerU 的页区间（0-based，闭区间）。

    MinerU 的协议是 `start_page_id` / `end_page_id`——**连续区间**，不是离散
    页列表。所以只能取目标页的最小到最大。若目标页不连续，中间的页也会
    被解析（多算一点，但语义正确）；这比构造非法请求好。

    只让 MinerU 解析缺内容的那些页——整份交给它算力浪费，而且千页文档
    的响应体可能击穿内存上限。
    """
    if targets is None:
        return None
    if not targets:
        return None
    return min(targets), max(targets)


def parse_mineru_pdf(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """整份 PDF 交给 MinerU，按页拆回 Pumice 的块。

    MinerU 是**文档级**引擎（一次请求出整份文档的版面分析结果），而路由器
    是逐页升档模型。两者的接口在这里对齐：路由把缺内容的页号集合交给
    `ctx.pages`，本插件只请求那些页，再用 `page_idx` 把结果映射回原始页号。

    ## 版本分流

    先探测服务端形态（`mineru_probe.py`，只读、无副作用），再二选一：

    - **3.x**（含探测失败）→ 本文件的 `POST /file_parse` 路径；
    - **4.1+ wrapper** → `mineru_v2.parse_mineru_v4_pdf`（端点、字段、响应体
      形状、middle JSON schema 全不同）；
    - **4.0.x / 4.1+ api-server** → 明确报 `unsupported`（前者选项走 query，
      后者没有同步单文件端点——两种分支都跑不通，静默当 3.x 试只会给出
      误导性的错误）。

    探测结果按服务基址缓存——同一个 MinerU 实例的版本不会变，每个任务探一次
    是白花 5 s 超时预算。
    """
    from pumice.plugins.mineru_v2 import parse_mineru_v4_pdf

    url = _service_url()
    kind = require_supported(_cached_probe(url))
    if kind == V4_WRAPPER:
        return parse_mineru_v4_pdf(
            data, ctx, service_url=url, timeout_s=_timeout()
        )
    return _parse_v3(data, ctx)


#: 探测结果缓存：`{服务基址: ProbeResult}`。MinerU 实例的版本不会中途变，
#: 每个任务探一次是白花超时预算。
_PROBE_CACHE: dict[str, ProbeResult] = {}


def _cached_probe(url: str) -> ProbeResult:
    cached = _PROBE_CACHE.get(url)
    if cached is not None:
        return cached
    result = probe(url)
    _PROBE_CACHE[url] = result
    logger.info(
        "mineru.probed",
        extra={"kind": result.kind, "version": result.version, "evidence": result.evidence},
    )
    return result


def _parse_v3(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """3.x 路径：`POST /file_parse` + `pdf_info[]` 的 middle JSON。"""
    targets = set(ctx.pages) if ctx.pages is not None else None
    if targets is not None and not targets:
        return []

    result = _post_file(data, "input.pdf", "application/pdf", _page_span(targets))
    middle = _load_middle_json(result)

    pdf_info = middle.get("pdf_info")
    if not isinstance(pdf_info, list):
        raise ParseError("corrupt", "MinerU 的 middle_json 缺少 pdf_info")

    results: list[PageResult] = []
    for index, page in enumerate(pdf_info):
        if not isinstance(page, dict):
            continue
        page_number = _normalize_page_number(page, index)
        if targets is not None and page_number not in targets:
            continue
        blocks = _page_blocks(page, page_number)
        warnings: tuple[str, ...] = ()
        if not blocks:
            warnings = ("mineru_page_empty",)
        results.append(
            PageResult(
                page_number=page_number,
                blocks=blocks,
                engine_id="mineru",
                warnings=warnings,
            )
        )
    return results


register(
    PluginSpec(
        name="mineru",
        formats=SUPPORTED_FORMATS,
        license_id="MIT",
        dependencies=("httpx",),
        handler=parse_mineru_pdf,
        egress=(),
        local_service=("127.0.0.1:8000",),
        exception=False,
        install_hint=(
            "复用客户既有的 MinerU 部署；设 PUMICE_MINERU_URL 指向 /file_parse 地址"
        ),
        capabilities=frozenset(
            {"layout", "table_structure", "reading_order", "bbox", "ocr"}
        ),
        cost_class="heavy",
        page_select="span",
        protocol="mineru-file_parse/3.2",
    )
)
