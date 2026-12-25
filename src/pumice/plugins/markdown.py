"""Markdown 插件：按 Markdown 结构切块，保留标题层级与语义。

为什么不让 `.md` 走纯文本管道：纯文本切块会把标题、列表、表格、代码块
全压成散行——消费方拿不到结构，RAG 的 chunk 切分质量直接受损（X9：
结构保真对 RAG 的边际收益大于单字识别率）。

选型：**markdown-it-py**（MIT，Python 侧事实标准——683M 月下载，是 mistune
的 8.3 倍；CommonMark 合规，token 结构与 JS 生态的 markdown-it 一致）。
运行期依赖只有 `mdurl`（MIT，URL 规范化）。

输出映射（ADR-003 的 `content_origin` + `heading_level` 核心字段）：

| Markdown | 产出块 | content_origin | heading_level |
|---|---|---|---|
| `# 标题` | TextBlock | `title` | 1..6 |
| 段落 | TextBlock | `body` | — |
| 列表项 | TextBlock | `list` | — |
| 代码块 | TextBlock | `code` | — |
| 表格 | **TableBlock**（HTML 主形式） | `table` | — |
| 引用 | TextBlock | `body` | — |

表格走 ADR-003 定的 HTML 主形式（唯一无损中间格式，Markdown 管道表会丢
合并单元格）——`markdown-it` 的表格扩展不支持合并单元格，遇到时降级成
纯文本块并记 warning，不静默丢弃。

字符偏移按 UTF-16 码元计，与 `plain-text` 插件口径一致（ADR-003）。
"""

from __future__ import annotations

import html
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import basis_fields
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import ContentOrigin, TableBlock, TextBlock


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _inline_text(token: Any) -> str:
    """取 inline token 的纯文本。

    链接、图片只取可见文字——URL 本身不是正文内容。链接目标另记到
    `pumice__md__links`（扩展位），供消费方按需取。
    """
    parts: list[str] = []
    for child in token.children or []:
        if child.type in ("text", "code_inline"):
            parts.append(child.content)
        elif child.type == "softbreak":
            parts.append("\n")
        elif child.type == "hardbreak":
            parts.append("\n")
    return "".join(parts)


def _inline_links(token: Any) -> list[str]:
    """收集 inline token 里的链接目标。"""
    links: list[str] = []
    for child in token.children or []:
        if child.type == "link_open":
            href = child.attrGet("href")
            if href:
                links.append(href)
    return links


def _escape(text: str) -> str:
    return html.escape(text, quote=True)


def _table_html(rows: list[list[str]], has_header: bool) -> str:
    """把表格格子转成 HTML 主形式（ADR-003）。"""
    parts = ["<table>"]
    for index, row in enumerate(rows):
        parts.append("<tr>")
        for cell in row:
            tag = "th" if (has_header and index == 0) else "td"
            parts.append(f"<{tag}>{_escape(cell)}</{tag}>")
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


def _split_front_matter(text: str) -> tuple[str, dict[str, str], int]:
    """剥出 YAML front matter。返回 (正文, 键值, 剥掉的行数)。

    front matter 是文档最前面的 `---\\n…\\n---\\n` 块（Jekyll / Hugo / Obsidian
    通用）。**必须在 `parser.parse` 之前剥掉**——否则 `---` 会被当成 thematic
    break，`key: value` 那些行会被当成正文段落，标题层级也跟着乱。

    只认**文件最开头**的那一块（前面允许 BOM 与空行）。文档中间的 `---` 是
    分割线，不是 front matter。

    **不解析 YAML 语法**：只按 `key: value` 逐行取标量。front matter 的消费方
    要的是「这份文档有哪些元数据」，不是完整的 YAML 语义（嵌套结构、锚点、
    多文档）。要完整 YAML 得引 pyyaml 且它的解析面比这里大得多——值不值得
    取决于有没有消费方真读嵌套字段。

    `---` 后面没闭合就当没有 front matter：宁可把整段当正文，也不猜哪一行
    是结束。
    """
    lines = text.splitlines(keepends=True)
    start = 0
    while start < len(lines) and not lines[start].strip():
        start += 1
    if start >= len(lines) or lines[start].strip() != "---":
        return text, {}, 0
    for end in range(start + 1, len(lines)):
        if lines[end].strip() in ("---", "..."):
            meta: dict[str, str] = {}
            for line in lines[start + 1 : end]:
                key, sep, value = line.partition(":")
                if sep and key.strip() and not key.lstrip().startswith("#"):
                    meta[key.strip()] = value.strip().strip("\"'")
            body = "".join(lines[end + 1 :])
            return body, meta, end + 1
    return text, {}, 0


def parse_markdown(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """解析 Markdown。

    `markdown-it` 惰性 import：解析器在子进程里跑（ADR-001 的每任务独立
    进程），但 import 仍放在函数内——同进程的其他路径不该为 Markdown
    付出加载成本。
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError("corrupt", f"不是合法 UTF-8 文本：{exc}") from exc

    try:
        from markdown_it import MarkdownIt
    except ImportError as exc:  # pragma: no cover - 缺依赖由准入期拦住
        raise ParseError(
            "plugin_error", "缺少 markdown-it-py，无法解析 Markdown"
        ) from exc

    # 偏移基底是**含 front matter 的原始全文**（M23）：`char_span` 给的是行范围，
    # `source[start:end]` 能取回该块的源片段。凭据按原始全文算，消费方拿源文件
    # 比对才对得上——按剥掉 front matter 的 body 算会对不上。
    source = text
    span_fields = basis_fields(source, "source_text")

    # front matter 在 parse 之前剥掉——见 `_split_front_matter` 的说明。
    body, front_matter, skipped = _split_front_matter(text)
    # 偏移要补偿被剥掉的行数，否则 front matter 之后的块全部前移。
    prefix = "".join(source.splitlines(keepends=True)[:skipped]) if skipped else ""
    text = body

    # commonmark + table：CommonMark 是事实标准方言，table 是 GFM 扩展。
    parser = MarkdownIt("commonmark").enable("table")

    blocks: list[TextBlock | TableBlock] = []
    warnings: list[str] = []
    links: list[str] = []

    # 字符偏移用 markdown-it 的 map：token.map 给出 [start, end] 行号，
    # 转成字符偏移需要逐行累加。
    line_starts = [_utf16_len(prefix)]
    for line in text.splitlines(keepends=True):
        line_starts.append(line_starts[-1] + _utf16_len(line))

    def char_span(token: Any) -> tuple[int | None, int | None]:
        span = token.map
        if not span:
            return None, None
        start = line_starts[span[0]]
        end_line = span[1] - 1 if span[1] > span[0] else span[0]
        end = line_starts[min(end_line + 1, len(line_starts) - 1)]
        return start, end

    tokens = parser.parse(text)
    index = 0
    total = len(tokens)
    while index < total:
        token = tokens[index]
        if token.type == "heading_open":
            inline = tokens[index + 1] if index + 1 < total else None
            if inline is None or inline.type != "inline":
                index += 1
                continue
            content = _inline_text(inline).strip()
            if content:
                start, end = char_span(token)
                blocks.append(
                    TextBlock(
                        page_number=0,
                        text=content,
                        char_start=start,
                        char_end=end,
                        **span_fields,
                        heading_level=int(token.tag[1:]),
                        content_origin="title",
                    )
                )
                links.extend(_inline_links(inline))
            index += 3
            continue

        if token.type == "paragraph_open":
            inline = tokens[index + 1] if index + 1 < total else None
            if inline is None or inline.type != "inline":
                index += 1
                continue
            content = _inline_text(inline).strip()
            if content:
                start, end = char_span(token)
                origin = _list_origin(tokens, index)
                blocks.append(
                    TextBlock(
                        page_number=0,
                        text=content,
                        char_start=start,
                        char_end=end,
                        **span_fields,
                        content_origin=origin,
                    )
                )
                links.extend(_inline_links(inline))
            index += 3
            continue

        if token.type == "fence":
            content = token.content.rstrip("\n")
            if content:
                start, end = char_span(token)
                blocks.append(
                    TextBlock(
                        page_number=0,
                        text=content,
                        char_start=start,
                        char_end=end,
                        **span_fields,
                        content_origin="code",
                    )
                )
                if token.info:
                    warnings.append(f"md_code_lang:{token.info.strip()}")
            index += 1
            continue

        if token.type == "code_block":
            content = token.content.rstrip("\n")
            if content:
                start, end = char_span(token)
                blocks.append(
                    TextBlock(
                        page_number=0,
                        text=content,
                        char_start=start,
                        char_end=end,
                        **span_fields,
                        content_origin="code",
                    )
                )
            index += 1
            continue

        if token.type == "table_open":
            rows, has_header, next_index = _collect_table(tokens, index)
            if rows:
                start, end = char_span(token)
                blocks.append(
                    TableBlock(
                        page_number=0,
                        html=_table_html(rows, has_header),
                        char_start=start,
                        char_end=end,
                        **span_fields,
                        content_origin="table",
                    )
                )
            index = next_index
            continue

        index += 1

    extra: dict[str, Any] = {}
    if links:
        extra["pumice__md__links"] = links
    if front_matter:
        # 元数据不是正文——不进 `content[]`（那会被 RAG 当检索单元），落扩展位
        # 让消费方按需取。
        extra["pumice__md__front_matter"] = front_matter
    return [
        PageResult(
            page_number=0,
            blocks=tuple(blocks),
            engine_id="markdown",
            warnings=tuple(warnings),
            extra=extra,
        )
    ]


def _list_origin(tokens: list[Any], paragraph_index: int) -> ContentOrigin:
    """判断段落是不是列表项。

    token 序列是 `list_open → list_item_open → paragraph_open`，所以从段落
    往前找最近的 `list_item_open` 就能判定；跳过已闭合的兄弟节点
    （`paragraph_close` / `*_close`）。
    """
    for previous in range(paragraph_index - 1, -1, -1):
        tag = tokens[previous].type
        if tag == "list_item_open":
            return "list"
        if tag in ("bullet_list_open", "ordered_list_open"):
            return "list"
        if tag.endswith("_close") or tag in ("paragraph_close", "blockquote_open"):
            continue
        return "body"
    return "body"


def _collect_table(
    tokens: list[Any], start_index: int
) -> tuple[list[list[str]], bool, int]:
    """收集表格的格子文本。返回 (行, 有表头, 下一个 token 下标)。"""
    rows: list[list[str]] = []
    row: list[str] = []
    has_header = False
    index = start_index + 1
    total = len(tokens)
    while index < total:
        token = tokens[index]
        if token.type == "table_close":
            index += 1
            break
        if token.type == "thead_open":
            has_header = True
        elif token.type == "tr_open":
            row = []
        elif token.type == "tr_close":
            rows.append(row)
        elif token.type in ("th_open", "td_open"):
            inline = tokens[index + 1] if index + 1 < total else None
            if inline is not None and inline.type == "inline":
                row.append(_inline_text(inline).strip())
            else:
                row.append("")
        index += 1
    return rows, has_header, index


register(
    PluginSpec(
        name="markdown",
        formats=frozenset({"markdown"}),
        license_id="MIT",
        handler=parse_markdown,
        egress=(),
        dependencies=("markdown_it", "mdurl"),
        capabilities=frozenset({"text_layer", "table_structure"}),
        cost_class="fast",
        page_select="none",
    )
)
