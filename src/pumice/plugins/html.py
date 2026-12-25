"""HTML 插件：标准库 html.parser 抽正文，不引第三方依赖。

与 mhtml 的正文抽取同源（那套 HTMLParser 直接可用），但这里按**块**产出并给
`content_origin` / `heading_level`——Html 的标题、列表、正文与 Markdown 一样
是结构化信号，不能全压成正文（RAG chunk 切分与「跳过导航区」依赖它）。
关闭标签与实体解码交给 `HTMLParser(convert_charrefs=True)`。
"""

from __future__ import annotations

from html.parser import HTMLParser

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import PARSED_BLOCKS_FIELDS, attach_basis
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock

_HEADING_TAGS = {f"h{level}": level for level in range(1, 7)}
_LIST_TAGS = frozenset({"li"})
_SKIP_TAGS = frozenset({"script", "style", "noscript"})
_LINEBREAK_TAGS = frozenset({"p", "div", "br", "tr", "td", "th", "section", "article"})


class _HtmlBlocks(HTMLParser):
    """把 HTML 切成块：标题带层级，列表项标 list，其余归正文。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str, int | None]] = []  # (text, origin, level)
        self._skip = 0
        self._heading = 0
        self._in_list = 0
        self._buffer: list[str] = []

    def _flush(self, origin: str = "body", level: int | None = None) -> None:
        text = "".join(self._buffer).strip()
        self._buffer = []
        if text:
            self.blocks.append((text, origin, level))

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if tag in _HEADING_TAGS:
            self._flush()
            self._heading = _HEADING_TAGS[tag]
            return
        if tag in _LIST_TAGS:
            self._flush()
            self._in_list += 1
            return
        if tag in _LINEBREAK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if tag in _HEADING_TAGS:
            level = self._heading or _HEADING_TAGS[tag]
            self._flush("title", min(level, 6))
            self._heading = 0
            return
        if tag in _LIST_TAGS:
            self._flush("list" if self._in_list else "body")
            self._in_list = max(0, self._in_list - 1)
            return
        if tag in _LINEBREAK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self._buffer.append(data)

    def close(self) -> None:  # 收尾：未闭合的文本归正文
        super().close()
        self._flush("title", min(self._heading, 6) if self._heading else None)


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def parse_html(data: bytes, ctx: EngineContext) -> list[PageResult]:
    text = data.decode("utf-8", errors="replace")
    parser = _HtmlBlocks()
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:  # noqa: BLE001 - 损坏 HTML 统一收敛
        raise ParseError("corrupt", "HTML 结构无法解析") from exc

    blocks: list[TextBlock] = []
    texts: list[str] = []
    offset = 0
    for block_text, origin, level in parser.blocks:
        texts.append(block_text)
        blocks.append(
            TextBlock(
                page_number=0,
                text=block_text,
                char_start=offset,
                char_end=offset + _utf16_len(block_text),
                **PARSED_BLOCKS_FIELDS,
                content_origin=origin,  # type: ignore[arg-type]
                heading_level=level,
            )
        )
        offset += _utf16_len(block_text) + 1
    return [
        PageResult(page_number=0, blocks=attach_basis(blocks, texts), engine_id="html")
    ]


register(
    PluginSpec(
        name="html",
        formats=frozenset({"html"}),
        license_id="MIT",
        handler=parse_html,
        egress=(),
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
        page_select="none",
    )
)
