"""纯文本插件：按行切块，字符偏移以 UTF-16 码元计。

## 编码

只解**能确定**的编码，不猜：

1. **BOM** → 按 BOM 声明的编码解（UTF-8 / UTF-16 LE / UTF-16 BE / UTF-32）。
   BOM 是文件自己声明的，不是推断。
2. **无 BOM 的 UTF-8** → 直接解。UTF-8 的字节序列自校验，非法字节几乎不可能
   恰好构造成另一个编码的合法文本。
3. **其余一律拒**，报 `corrupt`。

**为什么不用 `charset-normalizer` 猜**：GBK 与 Big5 的字节域重叠，同一份字节
能严格往返成两种编码、两种都无替换符（实测：GBK 的「第一行」被探成 Big5
得到「菴珨俴」）。它的 `chaos` / `coherence` 在短文本上全是 0，没有区分力。

误判的代价不对称：猜错会**静默产出乱码**——用户拿到一份看起来正常、实际
全是错字的文本，RAG 索引进去之后没法发现。报 `corrupt` 至少让人知道要
转码。所以宁可拒，不猜。

要支持 GBK/GB18030/Big5，得让调用方**显式声明**编码（`ctx.options`），那是
另一个功能——见 `docs/research/19-file-parser-api-parity-audit-2026.md` M13。
"""

from __future__ import annotations

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import basis_fields
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock

#: BOM → 编码。顺序有讲究：UTF-32 LE 的 BOM（`FF FE 00 00`）以 UTF-16 LE 的
#: BOM 开头，所以长的排前面。
_BOMS: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xef\xbb\xbf", "utf-8"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)


def _decode(data: bytes) -> str:
    """按 BOM 或 UTF-8 解码；都不成立就报 `corrupt`。"""
    for bom, encoding in _BOMS:
        if not data.startswith(bom):
            continue
        try:
            text = data[len(bom) :].decode(encoding, errors="strict")
        except UnicodeDecodeError as exc:
            # 有 BOM 却不合法：文件声明的编码自己就不自洽，不给第二次机会。
            raise ParseError(
                "corrupt",
                f"文件带 {encoding} BOM 但内容不是合法 {encoding}：{exc}",
            ) from exc
        # UTF-16/32 解出的文本可能含 NUL（BOM 长度算错时的典型症状）。
        if "\x00" in text:
            raise ParseError(
                "corrupt",
                f"文件带 {encoding} BOM 但解出 NUL 字符——字节长度与编码不符",
            )
        return text

    try:
        return data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        # 不用 charset-normalizer 猜——见模块 docstring「为什么不用」。
        raise ParseError(
            "corrupt",
            f"不是合法 UTF-8 文本（{exc.reason}，偏移 {exc.start}）。"
            "无 BOM 的非 UTF-8 文本（GBK/GB18030/Big5/Shift_JIS）需要先转码——"
            "自动猜测会静默产出乱码。",
        ) from exc


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def parse_txt(data: bytes, ctx: EngineContext) -> list[PageResult]:
    text = _decode(data)

    # 偏移相对**源文件全文**（`text[start:end]` 能取回块文本），所以凭据按全文算。
    span_fields = basis_fields(text, "source_text")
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
                    **span_fields,
                )
            )
        utf16_offset += _utf16_len(raw)
    return [PageResult(page_number=0, blocks=tuple(blocks), engine_id="plain-text")]


register(
    PluginSpec(
        name="plain-text",
        # 结构化文本格式（json / jsonl / yaml）也走这里——它们本来就是文本，
        # 按行切块对 RAG 检索够用。要语法级结构得解析，那是另一个功能。
        # XML 不在内：它要过 `parse_xml_bytes` 的实体/深度闸，单独有插件。
        formats=frozenset({"txt", "json", "jsonl", "yaml"}),
        license_id="MIT",
        handler=parse_txt,
        egress=(),
        capabilities=frozenset({"text_layer"}),
        cost_class="fast",
        page_select="none",
    )
)
