"""HTML 格式：抽正文并保留结构信号（标题层级 / 列表 / 正文）。"""

from __future__ import annotations

import pytest

from pumice.plugins.registry import load_modules
from pumice.router import route


@pytest.fixture(autouse=True)
def _loaded():
    load_modules()


HTML = b"""<html><head><style>p{color:red}</style></head>
<body>
<h1>Main Title</h1>
<p>hello world</p>
<h2>Sub Title</h2>
<ul><li>item one</li><li>item two</li></ul>
<script>alert(1)</script>
</body></html>"""


def test_html_blocks_strip_tags_and_keep_structure():
    """HTML 不能原样输出标签——要抽正文并按结构标 content_origin。"""
    result = route(HTML, "html").result
    texts = [block.text for block in result.content if block.type == "text"]

    # 标签与 script/style 内容都不能出现在正文里
    joined = "\n".join(texts)
    assert "<h1>" not in joined
    assert "alert(1)" not in joined
    assert "color:red" not in joined

    by_text = {block.text: block for block in result.content if block.type == "text"}
    assert by_text["Main Title"].content_origin == "title"
    assert by_text["Main Title"].heading_level == 1
    assert by_text["Sub Title"].heading_level == 2
    assert by_text["hello world"].content_origin == "body"
    assert by_text["item one"].content_origin == "list"


def test_html_heading_levels_stay_within_schema_bounds():
    """`h7` 不存在但 h1..h6 全在——层级不能越界（Core Schema `le=6`）。"""
    payload = b"".join(f"<h{level}>H{level}</h{level}>".encode() for level in range(1, 7))
    result = route(payload, "html").result
    for block in result.content:
        if block.type == "text" and block.heading_level is not None:
            assert 1 <= block.heading_level <= 6
