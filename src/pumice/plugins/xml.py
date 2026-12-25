"""XML 插件：过 `parse_xml_bytes` 的安全闸后按元素产出块。

## 为什么单独一个插件而不走 `plain-text`

XML 在文本层面完全合法的内容，交给 XML 解析器就可能出事：`<!ENTITY>` 声明
是纯文本，但 lxml 会去展开它（billion laughs / 外部实体读取）。所以 XML 必须
过 `common.parse_xml_bytes` 的四道闸——实体声明拒收、`resolve_entities=False`、
`no_network=True`、`huge_tree=False`，外加深度与字节上限（NFR-LIM-8 /
NFR-SEC-9）。

`plain-text` 按行切块完全绕过这些闸，所以 XML 不进它的 `formats`。

## 产出什么

按元素产出块：每个元素的 `text`（开标签后、第一个子元素前的文本）与其 `tail`
（闭标签后、下一兄弟前的文本）各算一块。**不产出属性值**——属性常是 id /
class / 坐标之类的机器数据，进正文会污染 RAG 的检索单元。

块边界跟着元素走，不保证与文档顺序完全一致：元素 `text` 与前一个元素的
`tail` 会分到不同块，这是有意的。

## 与 HTML 插件的区别

HTML 走标准库 `html.parser`（HTML 不是良构的，解析器必须容错）；XML 走 lxml
（良构性是契约，解析失败要报 `corrupt` 而不是尽力猜）。
"""

from __future__ import annotations

from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, PageResult
from pumice.plugins.common import (
    PARSED_BLOCKS_FIELDS,
    attach_basis,
    parse_xml_bytes,
)
from pumice.plugins.registry import PluginSpec, register
from pumice.schema import TextBlock


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _clean(text: str | None) -> str:
    """压缩空白。XML 的缩进与换行是排版，不是内容。"""
    return " ".join((text or "").split())


def _blocks(root: Any) -> list[str]:
    """按元素收集文本块。只收有内容的叶子元素。

    用 `root.iter()` 遍历全部后代（含 root 自己），每个元素贡献：
    - 自己的 `text`（开标签后、第一个子元素前的文本）；
    - 自己的 `tail`（闭标签后、下一兄弟前的文本）——归到**自己**名下，
      这样「元素 + 它后面的散文本」是一个块。

    注释与处理指令的 `tag` 不是 `str`（lxml 给 `etree.Comment` 函数），
    跳过——它们不该进正文。

    不产出属性值：属性常是 id / class / 坐标之类的机器数据，进正文会污染
    RAG 的检索单元。
    """
    out: list[str] = []
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        own = _clean(element.text)
        if own:
            out.append(own)
        tail = _clean(element.tail)
        if tail:
            out.append(tail)
    return out


def parse_xml(data: bytes, ctx: EngineContext) -> list[PageResult]:
    """解析 XML 并按元素产出块。

    解析失败报 `corrupt`——XML 的良构性是契约，不做容错猜测（那是 HTML 的
    活）。安全闸在 `parse_xml_bytes` 里。
    """
    root = parse_xml_bytes(data)
    blocks: list[TextBlock] = []
    texts: list[str] = []
    offset = 0
    for text in _blocks(root):
        texts.append(text)
        blocks.append(
            TextBlock(
                page_number=0,
                page_label="1",
                text=text,
                char_start=offset,
                char_end=offset + _utf16_len(text),
                **PARSED_BLOCKS_FIELDS,
            )
        )
        offset += _utf16_len(text) + 1
    if not blocks:
        raise ParseError("empty", "XML 解析成功但没有任何文本内容")
    return [
        PageResult(page_number=0, blocks=attach_basis(blocks, texts), engine_id="xml")
    ]


register(
    PluginSpec(
        name="xml",
        formats=frozenset({"xml"}),
        license_id="MIT",
        handler=parse_xml,
        egress=(),
        dependencies=("lxml",),
        capabilities=frozenset({"native_structure", "text_layer"}),
        cost_class="fast",
        page_select="none",
    )
)
