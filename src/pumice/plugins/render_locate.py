"""渲染定位：把文本块映射到渲染页面的坐标。

**为什么需要**：DOCX/XLSX 是流式文档，OOXML 里没有页面概念——段落只有
文档流位置，没有「在第几页的第几行」。Docling 维护者对同一问题给的正式
答复是：

> "You will not be able obtain bounding box and page information for `.docx`
> files, since internally `.docx` files do not track these information, they
> are simply a tree of text elements. Page information result from rendering
> `.docx` files through a viewer (e.g., MS Word). If you require these
> information, you should convert to `pdf` before ingestion."

（docling-project/docling discussion #997）

**所以本模块的做法就是那条路**：先渲染成 PDF，再在渲染结果上定位。

**为什么用「渲染」而不是「直接算」**：字体的实际排版由渲染器决定（字体
替换、行距调整、表格自动行高都会改变位置）。自己算 OOXML 的坐标等于
重新实现一遍排版引擎——那是渲染器已经做好的事，而且会算错。

**坐标口径**：0..1 归一化、左上原点（ADR-003 §4）。渲染页的尺寸与 PDF 页
尺寸一致，归一化后与前端 pdf.js 的渲染 viewport 对齐。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from pumice.plugins.common import clamp_bbox
from pumice.schema import BBox, TextBlock

# 定位用的词序列与页上的词序列都要压掉空白，才能逐词比对。
_WS = re.compile(r"\s+")
_CJK = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def _normalize(text: str) -> str:
    return _WS.sub("", text)


def _target_text(text: str) -> str | None:
    """把块文本收敛成可搜索的目标串；太碎的返回 None。

    宁缺毋滥：单个英文词（"Name"）满页都可能出现，匹配到哪都不可信。
    但中文没有空格——pdfplumber 把「这一段应能在渲染视图上看到…」整句
    当成一个词（实测），按「至少两个词」会把中文段落全拒掉。所以遇到
    CJK 文本时改按字符数判断：够长就搜。
    """
    words = [_normalize(word) for word in text.split()]
    words = [word for word in words if word]
    target = "".join(words)
    if len(target) < 2:
        return None
    if len(words) < 2 and not (_CJK.search(target) and len(target) >= 4):
        return None
    return target


@dataclass(frozen=True)
class PageGeometry:
    """一页的渲染结果：词的位置与页面尺寸。"""

    width: float
    height: float
    words: tuple[tuple[str, float, float, float, float], ...]

    @property
    def empty(self) -> bool:
        return not self.words


def _extract_page_geometry(pdf_bytes: bytes) -> list[PageGeometry]:
    """从渲染出的 PDF 提取每页的词位置。"""
    try:
        import pdfplumber
    except ImportError:  # pragma: no cover - 缺依赖时跳过定位
        return []

    pages: list[PageGeometry] = []
    try:
        # pdfplumber 要的是文件流，不是 bytes。
        with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
            for page in pdf.pages:
                words = tuple(
                    (
                        str(word.get("text", "")),
                        float(word.get("x0", 0.0)),
                        float(word.get("top", 0.0)),
                        float(word.get("x1", 0.0)),
                        float(word.get("bottom", 0.0)),
                    )
                    for word in (page.extract_words() or ())
                )
                pages.append(
                    PageGeometry(
                        width=float(page.width or 0.0),
                        height=float(page.height or 0.0),
                        words=words,
                    )
                )
    except Exception:  # noqa: BLE001 - 定位失败不该让整个解析失败
        return []
    return pages


def _locate_block(
    block: TextBlock, pages: list[PageGeometry], start_page: int
) -> tuple[int, BBox] | None:
    """在渲染页里找一个文本块。返回 (页下标, 归一化 bbox)。

    **找不到就不给坐标**——宁可没坐标，也不要给错的坐标（错的坐标会让
    可视化把内容对到错误的位置，比没有更糟）。
    """
    # 先按空白切词，再逐词压掉词内空白（渲染后词间可能有换行/空格差异）。
    target = _target_text(block.text)
    if target is None:
        return None
    return _find_in_pages(target, pages, start_page)


def locate_tables(
    results: list[Any],
    pdf_bytes: bytes,
) -> dict[int, tuple[int, BBox]]:
    """给表格块定位。返回 {结果下标: (页下标, bbox)}。

    表格在渲染后是一个矩形区域：取表格里**所有单元格文字**在页上的并集
    框。单元格文字按表格顺序连续出现在渲染页上——用整张表的文字串做
    一次连续匹配即可。
    """
    pages = _extract_page_geometry(pdf_bytes)
    if not pages:
        return {}

    located: dict[int, tuple[int, BBox]] = {}
    cursor = 0
    for index, result in enumerate(results):
        for block in getattr(result, "blocks", ()) or ():
            if getattr(block, "type", "") != "table":
                continue
            text = _table_text(str(getattr(block, "html", "") or ""))
            target = _target_text(text)
            if target is None:
                continue
            found = _find_in_pages(target, pages, cursor)
            if found is None:
                continue
            page_index, bbox = found
            located[index] = (page_index, bbox)
            cursor = page_index
            break
    return located


_TAG = re.compile(r"<[^>]+>")


def _table_text(html: str) -> str:
    """从表格 HTML 里取出全部文字（按单元格顺序）。"""
    return _TAG.sub(" ", html)


def _find_in_pages(
    target: str, pages: list[PageGeometry], start_page: int
) -> tuple[int, BBox] | None:
    """在页序列里找一段文字，返回 (页下标, 归一化 bbox)。"""
    for page_index in range(start_page, len(pages)):
        page = pages[page_index]
        if page.empty or page.width <= 0 or page.height <= 0:
            continue
        joined = "".join(word for word, *_ in page.words)
        offset = joined.find(target)
        if offset < 0:
            continue
        consumed = 0
        matched: list[tuple[str, float, float, float, float]] = []
        for word in page.words:
            start = consumed
            consumed += len(_normalize(word[0]))
            if start < offset + len(target) and consumed > offset:
                matched.append(word)
        if not matched:
            continue
        bbox = clamp_bbox(
            min(w[1] for w in matched) / page.width,
            min(w[2] for w in matched) / page.height,
            max(w[3] for w in matched) / page.width,
            max(w[4] for w in matched) / page.height,
        )
        if bbox is None:
            return None
        return page_index, bbox
    return None


def locate_blocks(
    blocks: list[Any],
    pdf_bytes: bytes,
    start_page: int = 0,
) -> dict[int, tuple[int, BBox]]:
    """给块补上渲染坐标。返回 {块下标: (页下标, bbox)}。

    块是文档流顺序，渲染页也是——所以从 `start_page` 开始往后找，不必
    每块都从头扫。
    """
    pages = _extract_page_geometry(pdf_bytes)
    if not pages:
        return {}

    located: dict[int, tuple[int, BBox]] = {}
    cursor = start_page
    for index, block in enumerate(blocks):
        if getattr(block, "type", "") != "text":
            continue
        text = str(getattr(block, "text", "") or "")
        if not text.strip():
            continue
        found = _locate_block(block, pages, cursor)  # type: ignore[arg-type]
        if found is None:
            continue
        page_index, bbox = found
        located[index] = (page_index, bbox)
        cursor = page_index
    return located
