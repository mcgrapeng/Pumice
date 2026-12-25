"""MHTML 插件：标准库 email 拆封 + html.parser 取正文，不引第三方依赖。"""

from __future__ import annotations

from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import PARSED_BLOCKS_FIELDS, attach_basis
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock

_BLOCK_TAGS = frozenset(
    {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "td"}
)
_SKIP_TAGS = frozenset({"script", "style"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)

    def text(self) -> str:
        return "".join(self.parts)


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _extract_body(data: bytes) -> str:
    try:
        message = BytesParser(policy=policy.default).parsebytes(data)
    except Exception as exc:
        raise ParseError("corrupt", "MHTML 结构无法解析") from exc
    fallback = ""
    for part in message.walk():
        content_type = part.get_content_type()
        if content_type not in ("text/html", "text/plain"):
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        if isinstance(payload, bytes):
            text = payload.decode(charset, errors="replace")
        elif isinstance(payload, str):
            text = payload
        else:
            continue
        if content_type == "text/html":
            return text
        fallback = fallback or text
    if not fallback:
        raise ParseError("corrupt", "MHTML 里没有可读正文")
    return fallback


def parse_mhtml(data: bytes, ctx: EngineContext) -> list[PageResult]:
    body = _extract_body(data)
    extractor = _TextExtractor()
    extractor.feed(body)
    text = extractor.text()

    blocks: list[TextBlock] = []
    texts: list[str] = []
    offset = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        texts.append(stripped)
        blocks.append(
            TextBlock(
                page_number=0,
                text=stripped,
                char_start=offset,
                char_end=offset + _utf16_len(stripped),
                **PARSED_BLOCKS_FIELDS,
            )
        )
        # 只按**产出的块**推进——`parsed_blocks` 基底是块文本按 `\n` 连接，
        # 与 `offset += len + 1` 逐字节对齐（空行与前导空白不进基底）。
        # 此前按「每行都推进」累加，偏移指向的是行首空白，凭据把它暴露出来。
        offset += _utf16_len(stripped) + 1
    return [
        PageResult(page_number=0, blocks=attach_basis(blocks, texts), engine_id="mhtml")
    ]


register(
    PluginSpec(
        name="mhtml",
        formats=frozenset({"mhtml"}),
        license_id="MIT",
        handler=parse_mhtml,
        egress=(),
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
        page_select="none",
    )
)
