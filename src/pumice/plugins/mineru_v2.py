"""MinerU 4.x 客户端（`mineru-kit file-parse-server`，4.1+）。

与 3.x（`mineru.py`）**协议完全不同**，不是加几个字段的事：

| 面 | 3.x | 4.1+ wrapper |
|---|---|---|
| 端点 | `POST /file_parse` | `POST /v1/file_parse` |
| multipart 文件字段 | `files`（复数，可多文件） | `file`（**单数**，恰好一个） |
| 表单字段 | 9 个（`lang_list` / `backend` / `effort` / …） | **7 个白名单**，多一个即 400 |
| 质量档位 | `effort`（medium/high） | `tier`（flash/basic/standard/advanced） |
| 页范围 | `start_page_id` / `end_page_id`（**0 基**闭区间） | `page_range`（**1 基**字符串） |
| 成功响应 | JSON，`middle_json` 是**字符串** | **二进制附件**（默认 ZIP） |
| middle JSON | `pdf_info[]` → `para_blocks` / `preproc_blocks` | `docvortex.middle` 2.0 → `pages[].blocks` |

契约来源：`docs/research/23-mineru-4x-contract-verified.md`（上游 tag
`mineru-4.5.1-released` 逐行核 + 用真实 `create_app` 跑请求矩阵）。

**白名单是硬约束**：`mineru/kit/file_parse/app.py:144`
`allowed = {"file", "request_id", "wait_timeout", "tier", "ocr_mode",
"page_range", "output_formats"}`，`:149-150` 任何多余字段或重复标量字段
直接 400。3.x 的全套载荷发过去就是 400（实测）。
"""

from __future__ import annotations

import io
import json
import logging
import math
import os
import zipfile
from html import escape
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import (
    PARSED_BLOCKS_FIELDS,
    attach_basis,
    clamp_bbox,
    utf16_len,
)
from pumice.schema import BBox, TableBlock, TextBlock

logger = logging.getLogger("pumice.mineru.v4")

# 环境变量。tier 是 4.x 的质量档位（3.x 的 effort 在 4.x 没有 HTTP 对应物——
# 它只作为内部解析档位存在，由 tier 决定）。
ENV_TIER = "PUMICE_MINERU_TIER"
ENV_OCR_MODE = "PUMICE_MINERU_OCR_MODE"
ENV_WAIT_TIMEOUT = "PUMICE_MINERU_WAIT_TIMEOUT"

#: 质量档位。默认 standard——不指定时上游按 `standard→basic→flash→advanced`
#: 自选，显式指定且不支持会 400 而不改档（`contracts.py:98-107`）。
DEFAULT_TIER = "standard"
#: OCR 模式。`auto/txt/ocr`，与 3.x 的 `parse_method` 同值域。
DEFAULT_OCR_MODE = "auto"
#: wrapper 的同步等待上限（秒）。默认 3600；给 0 会拿到 202 需轮询。
DEFAULT_WAIT_TIMEOUT = 1800

#: ZIP 里 middle JSON 的**确切路径**（根层、无目录前缀）。
#: `mineru/parser/task_outputs.py:31` 写 `entries["middle_json.json"]`。
MIDDLE_JSON_ENTRY = "middle_json.json"

#: ZIP 解压总量上限（防 ZIP 炸弹）。与 middle JSON 字节上限**双卡**：
#: 单条目卡住解析规模，总量卡住「塞一堆小条目把内存吃光」。
DEFAULT_MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024

#: 页面矫正的坐标变换在 `extensions` 里的键。
#: `mineru/integrations/source_geometry.py:14` `SOURCE_TRANSFORMS`。
SOURCE_TRANSFORMS_KEY = "mineru_source_transforms"

#: 页尺寸在 `extensions.docvortex_layout.pages[]` 里（页本身只有 page_idx + blocks）。
LAYOUT_EXTENSION_KEY = "docvortex_layout"

#: 16 个顶层块 discriminator（`docvortex/schema.py:148-163` `PageBlockTypes`）。
#: 视觉父块的 `content` 只能是 `{table_body, table_caption, table_footnote}` 之类。
_TEXT_BLOCK_TYPES = frozenset(
    {
        "aside_text",
        "code",
        "doc_title",
        "equation",
        "footer",
        "header",
        "index",
        "list",
        "page_footnote",
        "page_number",
        "paragraph_title",
        "ref_text",
        "text",
    }
)
_TABLE_BLOCK_TYPES = frozenset({"table"})


def _tier() -> str:
    return os.environ.get(ENV_TIER, "").strip() or DEFAULT_TIER


def _ocr_mode() -> str:
    return os.environ.get(ENV_OCR_MODE, "").strip() or DEFAULT_OCR_MODE


def _wait_timeout() -> int:
    raw = os.environ.get(ENV_WAIT_TIMEOUT, "").strip()
    if not raw:
        return DEFAULT_WAIT_TIMEOUT
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_WAIT_TIMEOUT
    return value if value > 0 else DEFAULT_WAIT_TIMEOUT


def _max_middle_json_bytes() -> int:
    """middle JSON 字节上限。复用 3.x 的环境变量——同一个运维口径。"""
    raw = os.environ.get("PUMICE_MINERU_MAX_MIDDLE_JSON_BYTES", "").strip()
    if not raw:
        return 50 * 1024 * 1024
    try:
        value = int(raw)
    except ValueError:
        return 50 * 1024 * 1024
    return value if value > 0 else 50 * 1024 * 1024


def _max_uncompressed_bytes() -> int:
    raw = os.environ.get("PUMICE_MINERU_MAX_UNCOMPRESSED_BYTES", "").strip()
    if not raw:
        return DEFAULT_MAX_UNCOMPRESSED_BYTES
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_UNCOMPRESSED_BYTES
    return value if value > 0 else DEFAULT_MAX_UNCOMPRESSED_BYTES


def page_range_of(targets: set[int] | None) -> str | None:
    """把 0 基页号集合转成 4.x 的 `page_range`（**1 基**字符串）。

    3.x 的 `start_page_id` / `end_page_id` 是 0 基闭区间；4.x 的 `page_range`
    是 1 基，支持离散集合（`1-3,7,10-12`）。离散集合**比 3.x 精确**——3.x 只能
    取 min..max，中间页会被白算。

    `None`（页数未知）→ 不传该字段（上游按全部页）；空集 → 同样不传（调用方
    会在 `parse_mineru_v4_pdf` 里提前返回空列表）。
    """
    if not targets:
        return None
    pages = sorted(targets)
    # 连续区间合并成 `a-b`，单页写成 `a`——上游两种都认。
    parts: list[str] = []
    start = prev = pages[0]
    for page in pages[1:]:
        if page == prev + 1:
            prev = page
            continue
        parts.append(f"{start + 1}-{prev + 1}" if start != prev else f"{start + 1}")
        start = prev = page
    parts.append(f"{start + 1}-{prev + 1}" if start != prev else f"{start + 1}")
    return ",".join(parts)


def _payload(page_range: str | None) -> dict[str, str]:
    """白名单内的表单字段。**多一个字段就 400**（`app.py:149-150`）。"""
    payload = {
        "tier": _tier(),
        "ocr_mode": _ocr_mode(),
        "wait_timeout": str(_wait_timeout()),
    }
    if page_range:
        payload["page_range"] = page_range
    # output_formats 不传：默认就是 `["default"]`（ZIP，含 middle_json.json）。
    # 显式传其它值（docx/html/latex）拿不到 middle JSON。
    return payload


def _post(
    url: str,
    data: bytes,
    file_name: str,
    mime: str,
    page_range: str | None,
    timeout_s: float,
) -> tuple[int, bytes, dict[str, str]]:
    """发一次请求，返回 (状态码, 响应体, 响应头)。"""
    import httpx

    try:
        response = httpx.post(
            url,
            files={"file": (file_name, data, mime)},
            data=_payload(page_range),
            timeout=timeout_s,
            trust_env=False,
            follow_redirects=False,
        )
    except httpx.TimeoutException as exc:
        raise ParseError("unsupported", "MinerU 服务超时") from exc
    except httpx.HTTPError as exc:
        # 连不上是部署问题，不是文档问题——让路由降级到下一档。
        raise ParseError("unsupported", "MinerU 服务不可用") from exc
    return response.status_code, response.content, dict(response.headers)


def _error_of(status: int, body: bytes) -> ParseError:
    """4.x 的错误体是 `{"error": {code, message, upstream_status}}`。

    `page_range_invalid` 经 wrapper 时 HTTP 是 **502**（`upstream_status=400`），
    所以不能只看状态码——错误码才是判据。
    """
    code = ""
    message = ""
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            code = str(error.get("code") or "")
            message = str(error.get("message") or "")
    if code == "invalid_api_key" or status == 401:
        # 鉴权失败是部署配置问题，不是文档问题。
        return ParseError("unsupported", "MinerU 服务鉴权失败（invalid_api_key）")
    if code == "unsupported_media_type" or status == 415:
        return ParseError("unsupported", "MinerU 服务不接受该请求形态")
    if code == "page_range_invalid":
        return ParseError("corrupt", f"MinerU 拒绝了页范围：{message}")
    detail = f"{code}: {message}" if code else f"HTTP {status}"
    return ParseError("corrupt", f"MinerU 服务返回错误（{detail}）")


def _extract_middle_from_zip(blob: bytes) -> bytes:
    """从附件 ZIP 里取根层的 `middle_json.json`。

    **双卡防 ZIP 炸弹**：单条目大小按 `PUMICE_MINERU_MAX_MIDDLE_JSON_BYTES`
    （与 3.x 同一口径），解压总量按 `PUMICE_MINERU_MAX_UNCOMPRESSED_BYTES`。
    只卡单条目挡不住「塞一万个 1 MB 小条目」。

    `ZipInfo.file_size` 是**声明值**，恶意 ZIP 可以谎报——所以读的时候还要
    累计真实读到的字节数，声明值只用来提前拒绝。
    """
    limit = _max_middle_json_bytes()
    total_limit = _max_uncompressed_bytes()
    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
    except (zipfile.BadZipFile, OSError) as exc:
        raise ParseError("corrupt", "MinerU 返回的附件不是合法 ZIP") from exc
    with archive:
        names = archive.namelist()
        if MIDDLE_JSON_ENTRY not in names:
            raise ParseError(
                "corrupt",
                f"MinerU 的 ZIP 里没有 {MIDDLE_JSON_ENTRY}（实有：{names[:8]}）",
            )
        # 先看声明值：超限直接拒，不必解压。
        declared_total = sum(info.file_size for info in archive.infolist())
        if declared_total > total_limit:
            raise ParseError(
                "corrupt",
                f"MinerU 的 ZIP 解压总量超过上限（{declared_total} > {total_limit} 字节）",
            )
        info = archive.getinfo(MIDDLE_JSON_ENTRY)
        if info.file_size > limit:
            raise ParseError(
                "corrupt",
                f"MinerU 的 middle_json 超过上限（{info.file_size} > {limit} 字节）",
            )
        # 再按真实读到的字节数卡——声明值可以撒谎。
        chunks: list[bytes] = []
        read = 0
        with archive.open(info) as stream:
            while True:
                chunk = stream.read(1 << 20)
                if not chunk:
                    break
                read += len(chunk)
                if read > limit:
                    raise ParseError(
                        "corrupt",
                        f"MinerU 的 middle_json 实际大小超过上限（> {limit} 字节）",
                    )
                chunks.append(chunk)
        return b"".join(chunks)


def _load_middle(blob: bytes, content_type: str) -> dict[str, Any]:
    """按 `Content-Type` 分派，拿到 middle JSON 对象。

    Pumice 只要 middle JSON，所以 `output_formats` 固定发 `default`——响应是
    ZIP。docx / html 附件拿不到 middle JSON，明确报出来而不是当 JSON 解析。
    """
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind in ("application/zip", "application/x-zip-compressed", ""):
        raw = _extract_middle_from_zip(blob)
    elif kind in (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "text/html",
    ):
        raise ParseError(
            "unsupported",
            f"MinerU 返回了 {kind} 附件——本插件只要 middle JSON（output_formats=default）",
        )
    else:
        raise ParseError("corrupt", f"MinerU 返回了意料之外的 Content-Type：{kind!r}")

    try:
        parsed = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ParseError("corrupt", "MinerU 的 middle_json 解析失败") from exc
    if not isinstance(parsed, dict):
        raise ParseError("corrupt", "MinerU 的 middle_json 不是对象")
    if parsed.get("schema") != "docvortex.middle":
        raise ParseError(
            "corrupt",
            f"middle_json 的 schema 不是 docvortex.middle（实为 {parsed.get('schema')!r}）",
        )
    return parsed


# ── 坐标：页面矫正回原文 ──────────────────────────────────────────


def _source_transform(
    extensions: Any, page_idx: int
) -> list[list[float]] | None:
    """取该页的 3×3 逆矩阵（`extensions.mineru_source_transforms[str(page_idx)]`）。

    4.5 起默认开启页面矫正（`config.py:624` `page_rectification: bool = True`），
    矫正页的 bbox 是**矫正后**坐标，回原文要左乘这个矩阵。缺页就沿用原坐标
    （`source_geometry.py:51-58` `source_page` 同样的口径）。
    """
    if not isinstance(extensions, dict):
        return None
    transforms = extensions.get(SOURCE_TRANSFORMS_KEY)
    if not isinstance(transforms, dict):
        return None
    matrix = transforms.get(str(page_idx))
    if not isinstance(matrix, list) or len(matrix) != 3:
        return None
    rows: list[list[float]] = []
    for row in matrix:
        if not isinstance(row, list) or len(row) != 3:
            return None
        try:
            rows.append([float(value) for value in row])
        except (TypeError, ValueError):
            return None
    return rows


#: 投影分量的下限。上游 `source_geometry.py` 用 `z <= 1e-6` 直接丢弃——
#: 低于它的第三分量意味着投影到无穷远，产生的框没有意义。
_MIN_PROJECTIVE_W = 1e-6


def _to_source_bbox(
    bbox: list[float], matrix: list[list[float]] | None
) -> list[float] | None:
    """把矫正后坐标投影回原文。**四步口径照抄上游**
    `mineru/integrations/source_geometry.py:32-48` `_source_bbox`：

    1. 四角各算 `z = g·x + h·y + i`；**`z <= 1e-6` 直接返回 `None`**（不产生框）；
    2. `u = (a·x + b·y + c)/z`、`v = (d·x + e·y + f)/z`；非有限值返回 `None`；
    3. 取四角投影的外接框，**裁到 `[0,1]`**；`left >= right` 或
       `top >= bottom`（白边/无效投影）返回 `None`；
    4. 矩阵作用于**显示方向的归一化坐标**，不重复应用 PDF 的 `/Rotate`。

    返回 `None` 表示「这个框投影后没有意义」——调用方据此不产出 bbox，而不是
    拿一个退化框去叠加（那会在界面上画出一条看不见的线）。
    """
    if matrix is None:
        return list(bbox)
    a, b, c = matrix[0]
    d, e, f = matrix[1]
    g, h, i = matrix[2]
    x0, y0, x1, y1 = bbox
    xs: list[float] = []
    ys: list[float] = []
    for cx, cy in ((x0, y0), (x0, y1), (x1, y0), (x1, y1)):
        z = g * cx + h * cy + i
        if z <= _MIN_PROJECTIVE_W:
            return None
        u = (a * cx + b * cy + c) / z
        v = (d * cx + e * cy + f) / z
        if not (math.isfinite(u) and math.isfinite(v)):
            return None
        xs.append(u)
        ys.append(v)
    left, right = max(0.0, min(xs)), min(1.0, max(xs))
    top, bottom = max(0.0, min(ys)), min(1.0, max(ys))
    if left >= right or top >= bottom:
        return None
    return [left, top, right, bottom]


# ── 块 → Pumice ────────────────────────────────────────────────────


def _inline_text(spans: Any) -> str:
    """`content: [InlineSpan]` → 纯文本。

    四种 span（`docvortex/schema.py:410-413`）：`text` / `equation_inline` /
    `code_inline` / `hyperlink`。`hyperlink` 的 `content` 是子 span 列表
    （`NonLinkInlineSpan`，结构上禁止嵌套 hyperlink）——所以递归取文本，
    **url 不进正文**：Pumice 的 `TextBlock` 没有链接字段，塞进文本会污染 RAG
    的检索单元。
    """
    if isinstance(spans, str):
        return spans
    if not isinstance(spans, list):
        return ""
    parts: list[str] = []
    for span in spans:
        if not isinstance(span, dict):
            continue
        kind = span.get("type")
        if kind == "hyperlink":
            parts.append(_inline_text(span.get("content")))
            continue
        content = span.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.append(_inline_text(content))
    return "".join(parts)


def _block_bbox(block: dict[str, Any], matrix: list[list[float]] | None) -> BBox | None:
    """取块的 bbox。4.x 恒为归一化 `[0,1]`（`schema.py:472-487`）。

    与 3.x 的区别：3.x 给绝对点值要除页尺寸，4.x **已经是归一化的**——所以
    这里不除，只做页面矫正的回投影。

    投影后无效（`_to_source_bbox` 返回 `None`）时不产出 bbox：宁可没有框，
    也不要一个退化框——后者会在原文上画出一条看不见的线。
    """
    raw = block.get("bbox")
    if not isinstance(raw, (list, tuple)) or len(raw) < 4:
        return None
    try:
        values = [float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3])]
    except (TypeError, ValueError):
        return None
    projected = _to_source_bbox(values, matrix)
    if projected is None:
        return None
    return clamp_bbox(projected[0], projected[1], projected[2], projected[3])


def _table_html(block: dict[str, Any]) -> str:
    """表格 HTML 在 `table.content[type=table_body].content`（4.x）。

    `TableBlock.content` 的 discriminator mapping 是 `{table_body,
    table_caption, table_footnote}`（生成 schema 实测），`_VisualBlockBase`
    强制**恰好一个 body**。

    **`content` 有两种形态**（`mineru/backend/analysis/pdf/tables.py:1056`）：
    安全 HTML，或 Flash OCR 表格的「OCR 空间投影文本」。后者**不是 HTML**——
    原样塞进 `TableBlock.html` 会让消费方拿到一堆裸文本却以为是表格结构。
    所以先判是否含 `<table`，不是就包成单格表（保住「这是表格」这个事实，
    不假装有结构）。
    """
    content = block.get("content")
    if not isinstance(content, list):
        return ""
    body: dict[str, Any] | None = None
    for child in content:
        if isinstance(child, dict) and child.get("type") == "table_body":
            body = child
            break
    if body is None:
        return ""

    raw = body.get("content")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return ""
        if "<table" in text.lower():
            return text
        # Flash OCR 的空间投影文本：包成单格表，保住「这是表格」的事实。
        return f"<table><tr><td>{escape(text)}</td></tr></table>"
    # InlineSpan 列表（无 HTML 时）。
    text = _inline_text(raw).strip()
    if not text:
        return ""
    return f"<table><tr><td>{escape(text)}</td></tr></table>"


def _page_blocks(
    page: dict[str, Any], page_number: int, matrix: list[list[float]] | None
) -> tuple[TextBlock | TableBlock, ...]:
    """一页的 `blocks[]` → Pumice 块。

    4.x 的页**只有两个键**（`schema.py:1048-1052` `PageInfo`：
    `page_idx` + `blocks`，`additionalProperties: false`）——3.x 的
    `para_blocks` / `preproc_blocks` 双列表去重问题在这里不存在。

    4.x 的 16 个块类型**天然对应** `ContentOrigin` 的槽位（`schema.py:95-112`
    的 `ContentOrigin` 字面量），所以 `content_origin` 能填准——这是 4.x 比
    3.x 强的地方：3.x 只有自由 `type` 字符串，标题层级与来源槽位都要靠猜。
    """
    blocks: list[TextBlock | TableBlock] = []
    offset = 0
    # 推进 offset 的文本序列——每页独立基底（offset 在本函数内重置）。
    span_texts: list[str] = []
    seen_tables: set[str] = set()
    for block in page.get("blocks") or ():
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if not isinstance(kind, str):
            continue
        bbox = _block_bbox(block, matrix)
        if kind in _TABLE_BLOCK_TYPES:
            html = _table_html(block)
            if not html or html in seen_tables:
                continue
            seen_tables.add(html)
            blocks.append(
                TableBlock(
                    page_number=page_number,
                    html=html,
                    bbox=bbox,
                    content_origin="table",
                )
            )
            continue
        if kind not in _TEXT_BLOCK_TYPES:
            # image / chart 等没有文本的块：4.x 的 image 走 image_body，
            # Pumice 的 ImageBlock 需要图片字节，这里不产出。
            continue
        text = _inline_text(block.get("content")).strip()
        if not text:
            continue
        heading = _heading_level(kind)
        blocks.append(
            TextBlock(
                page_number=page_number,
                page_label=str(page_number + 1),
                text=text,
                char_start=offset,
                char_end=offset + utf16_len(text),
                **PARSED_BLOCKS_FIELDS,
                bbox=bbox,
                heading_level=heading,
                # `heading_level` 必须配 `content_origin='title'`
                # （`schema.py:123-126` 的 model_validator）。
                content_origin="title" if heading is not None else _origin_of(kind),
            )
        )
        span_texts.append(text)
        offset += utf16_len(text) + 1
    return attach_basis(blocks, span_texts)


def _origin_of(kind: str) -> str:
    """4.x 块类型 → `ContentOrigin` 槽位。

    `ContentOrigin` 的字面量（`schema.py:95-112`）：body / title / list /
    table / header / footer / footnote / code / …。4.x 的 16 个类型多数能
    一一对应，对不上的落 `body`（默认槽位）。
    """
    return _ORIGIN_BY_TYPE.get(kind, "body")


#: 4.x 顶层块类型 → `ContentOrigin`。标题类由 `_heading_level` 单独处理
#: （它们必须配 `title`，不能走这张表）。
_ORIGIN_BY_TYPE: dict[str, str] = {
    "aside_text": "body",
    "code": "code",
    "equation": "body",
    "footer": "footer",
    "header": "header",
    "index": "list",
    "list": "list",
    "page_footnote": "footnote",
    "page_number": "footer",
    "ref_text": "body",
    "text": "body",
}


def _heading_level(kind: str) -> int | None:
    """4.x 用块类型表达标题（`doc_title` / `paragraph_title`），没有数值级别。

    `doc_title` → 1；`paragraph_title` → 2。其它块 None。
    """
    if kind == "doc_title":
        return 1
    if kind == "paragraph_title":
        return 2
    return None


def parse_mineru_v4_pdf(
    data: bytes, ctx: EngineContext, *, service_url: str, timeout_s: float
) -> list[PageResult]:
    """整份 PDF 交给 4.x wrapper，按页拆回 Pumice 的块。

    端点从 `service_url` 规范化成 `{root}/v1/file_parse`（`base_url` 已剥掉
    3.x 的 `/file_parse` 后缀）。
    """
    from pumice.plugins.mineru_probe import base_url

    targets = set(ctx.pages) if ctx.pages is not None else None
    if targets is not None and not targets:
        return []

    url = f"{base_url(service_url)}/v1/file_parse"
    status, body, headers = _post(
        url, data, "input.pdf", "application/pdf", page_range_of(targets), timeout_s
    )
    if status == 202:
        # wait_timeout 到期：上游仍在跑，要轮询 `Location`。**202 不取消上游
        # 工作**（`app.py:231-235`），所以这里明确报超时而不是悄悄丢任务。
        raise ParseError(
            "timeout",
            f"MinerU 在 {_wait_timeout()}s 内未完成（HTTP 202），"
            f"上游任务仍在跑；调大 {ENV_WAIT_TIMEOUT} 或改用异步 Tasks",
        )
    if status >= 400:
        raise _error_of(status, body)

    middle = _load_middle(body, headers.get("content-type", ""))
    pages = middle.get("pages")
    if not isinstance(pages, list):
        raise ParseError("corrupt", "MinerU 的 middle_json 缺少 pages")

    extensions = middle.get("extensions")
    results: list[PageResult] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        if not isinstance(page_idx, int) or isinstance(page_idx, bool):
            continue
        if targets is not None and page_idx not in targets:
            continue
        matrix = _source_transform(extensions, page_idx)
        blocks = _page_blocks(page, page_idx, matrix)
        warnings: tuple[str, ...] = ()
        if not blocks:
            warnings = ("mineru_page_empty",)
        results.append(
            PageResult(
                page_number=page_idx,
                blocks=blocks,
                engine_id="mineru",
                warnings=warnings,
            )
        )
    return results
