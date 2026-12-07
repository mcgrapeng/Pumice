"""纯文本插件：按行切块，字符偏移以 UTF-16 码元计。"""

from __future__ import annotations

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def parse_txt(data: bytes, ctx: EngineContext) -> list[PageResult]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ParseError("corrupt", f"不是合法 UTF-8 文本：{exc}") from exc

    blocks: list[TextBlock] = []
    utf16_offset = 0
    for raw in text.splitlines(keepends=True):
        stripped = raw.strip()
        if stripped:
            lead = len(raw) - len(raw.lstrip())
            utf16_start = utf16_offset + _utf16_len(raw[:lead])
            blocks.append(
                TextBlock(
                    page_number=0,
                    text=stripped,
                    char_start=utf16_start,
                    char_end=utf16_start + _utf16_len(stripped),
                    char_basis="utf16",
                )
            )
        utf16_offset += _utf16_len(raw)
    return [PageResult(page_number=0, blocks=tuple(blocks), engine_id="plain-text")]


register(
    PluginSpec(
        name="plain-text",
        formats=frozenset({"txt"}),
        license_id="MIT",
        handler=parse_txt,
        egress=(),
    )
)
