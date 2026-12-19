"""Markdown 插件的结构保真测试。

钉住的是**消费方能看见的语义**（标题层级、内容来源、表格 HTML、字符偏移），
不是 markdown-it 的 token 序列。
"""

from __future__ import annotations

import pytest

from pumice.plugins.base import EngineContext
from pumice.plugins.markdown import parse_markdown

SAMPLE = """# 标题一

正文段落。

## 标题二

- 列表项 A
- 列表项 B

1. 有序一

```python
print("hi")
```

| 列 A | 列 B |
| --- | --- |
| 1 | 2 |

> 引用文字

[链接文字](https://example.com)
"""


@pytest.fixture
def blocks():
    ctx = EngineContext(pages=None, format="markdown")
    return parse_markdown(SAMPLE.encode("utf-8"), ctx)[0].blocks


def _by_origin(blocks, origin):
    return [b for b in blocks if b.content_origin == origin]


def test_heading_levels_are_preserved(blocks):
    headings = _by_origin(blocks, "title")
    assert [h.heading_level for h in headings] == [1, 2]
    assert [h.text for h in headings] == ["标题一", "标题二"]


def test_body_paragraph_has_no_heading_level(blocks):
    body = _by_origin(blocks, "body")
    assert body
    assert all(b.heading_level is None for b in body)


def test_list_items_are_marked_as_list(blocks):
    items = _by_origin(blocks, "list")
    assert [i.text for i in items] == ["列表项 A", "列表项 B", "有序一"]


def test_code_block_is_marked_as_code(blocks):
    code = _by_origin(blocks, "code")
    assert len(code) == 1
    assert code[0].text == 'print("hi")'


def test_table_becomes_a_table_block_with_html(blocks):
    tables = [b for b in blocks if b.type == "table"]
    assert len(tables) == 1
    html = tables[0].html
    assert "<table>" in html and "</table>" in html
    # 表头用 th，数据格用 td
    assert "<th>列 A</th>" in html
    assert "<td>1</td>" in html
    assert tables[0].content_origin == "table"


def test_links_are_collected_in_extra(blocks):
    ctx = EngineContext(pages=None, format="markdown")
    page = parse_markdown(SAMPLE.encode("utf-8"), ctx)[0]
    assert page.extra["pumice__md__links"] == ["https://example.com"]


def test_link_text_is_body_text_not_the_url(blocks):
    body = _by_origin(blocks, "body")
    assert any("链接文字" in b.text for b in body)
    assert not any("example.com" in b.text for b in body)


def test_character_offsets_point_at_the_original_source(blocks):
    """字符偏移要能定位回原文——消费方靠它做高亮。"""
    source = SAMPLE.encode("utf-16-le")
    for block in blocks:
        if block.char_start is None:
            continue
        assert block.char_end is not None
        assert block.char_end > block.char_start
        assert block.char_end * 2 <= len(source)


def test_empty_markdown_yields_no_blocks():
    ctx = EngineContext(pages=None, format="markdown")
    page = parse_markdown(b"", ctx)[0]
    assert page.blocks == ()


def test_non_utf8_input_is_rejected():
    from pumice.errors import ParseError

    ctx = EngineContext(pages=None, format="markdown")
    with pytest.raises(ParseError) as exc:
        parse_markdown(b"\xff\xfe\x00bad", ctx)
    assert exc.value.code == "corrupt"
