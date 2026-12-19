"""逐页结构健康度与 MinerU bbox 的回归测试。

这两个能力是「解析结果 ↔ 原文对照」与「每页质量面板」的原料
（见 docs/research/12-visualization-and-architecture-benchmark.md §9）。
"""

from __future__ import annotations

from pumice.quality import (
    PageQuality,
    check_result,
    detect_continuity_breaks,
)
from pumice.schema import SCHEMA_VERSION, ParsedFile, TextBlock


def _parsed(*blocks: TextBlock) -> ParsedFile:
    return ParsedFile(schema_version=SCHEMA_VERSION, content=list(blocks))


# --------------------------------------------------------------------------
# 逐页健康度
# --------------------------------------------------------------------------


def test_page_garble_ratio_is_computed_per_page():
    """乱码率必须逐页算——整文档平均会把坏页稀释掉。"""
    result = _parsed(
        TextBlock(page_number=0, page_label="1", text="正常页面内容，" * 50),
        TextBlock(page_number=1, page_label="2", text=("\ufffd" * 100)),
    )
    report = check_result(result, duration_s=0.1)
    by_page = {page.page_number: page for page in report.pages}
    assert by_page[0].garble_ratio == 0.0
    assert by_page[1].garble_ratio > 0.9


def test_document_grade_takes_the_worst_page():
    """文档级等级取最差的一页，不取平均。

    一个 100 页文档里有一页全乱码，平均分仍然很高，但那一页进 RAG
    就是噪声——体感由最差页决定。
    """
    result = _parsed(
        TextBlock(page_number=0, page_label="1", text="正常内容。" * 50),
        TextBlock(page_number=1, page_label="2", text=("\ufffd" * 100)),
    )
    report = check_result(result, duration_s=0.1)
    assert report.grade == "poor"


def test_garble_above_ceiling_is_poor_not_just_fair():
    """乱码率超过 NFR 的上限就是 poor——3% 的噪声对 RAG 是实打实的污染。"""
    result = _parsed(
        TextBlock(page_number=0, page_label="1", text=("正常。" * 200) + ("\ufffd" * 20)),
    )
    report = check_result(result, duration_s=0.1)
    assert report.pages[0].grade == "poor"


def test_continuity_break_is_attributed_to_the_earlier_page():
    """断裂归属到前页——面板要能直接说「第 N 页结尾断了」。"""
    result = _parsed(
        TextBlock(page_number=0, page_label="1", text="这段没有句号结尾"),
        TextBlock(page_number=1, page_label="2", text="接上后半句。"),
    )
    report = check_result(result, duration_s=0.1)
    breaks = {page.page_number: page.breaks for page in report.pages}
    assert breaks[0] == ["paragraph"]
    assert breaks.get(1, []) == []


def test_broken_boundary_downgrades_the_page_grade():
    """边界断裂是结构问题，比乱码严重——该页不该是 good。"""
    result = _parsed(
        TextBlock(page_number=0, page_label="1", text="没有句号的结尾"),
        TextBlock(page_number=1, page_label="2", text="接上。"),
    )
    report = check_result(result, duration_s=0.1)
    assert report.pages[0].grade in ("poor", "fair")
    assert report.grade in ("poor", "fair")


def test_clean_document_is_excellent():
    result = _parsed(
        TextBlock(page_number=0, page_label="1", text="第一页内容完整。"),
        TextBlock(page_number=1, page_label="2", text="第二页内容完整。"),
    )
    report = check_result(result, duration_s=0.1)
    assert report.grade == "excellent"
    assert all(page.grade == "excellent" for page in report.pages)


def test_detect_continuity_breaks_keeps_its_public_shape():
    """对外的 `detect_continuity_breaks` 仍返回字符串列表——既有调用方不受影响。"""
    result = _parsed(
        TextBlock(page_number=0, page_label="1", text="没有句号的结尾"),
        TextBlock(page_number=1, page_label="2", text="接上。"),
    )
    breaks = detect_continuity_breaks(result)
    assert breaks == ["paragraph"]
    assert all(isinstance(item, str) for item in breaks)


def test_grade_of_page_without_content_is_unspecified():
    """没有内容就没有等级——不能报 excellent。"""
    assert PageQuality(page_number=0).grade == "excellent"
    report = check_result(_parsed(), duration_s=0.1)
    assert report.grade == "unspecified"


def test_table_only_page_still_gets_a_grade():
    """整页都是表格的文档不能报 unspecified——看起来像没解析过。"""
    from pumice.schema import TableBlock

    result = ParsedFile(
        schema_version=SCHEMA_VERSION,
        content=[TableBlock(page_number=0, html="<table><tr><td>值</td></tr></table>")],
    )
    report = check_result(result, duration_s=0.1)
    assert len(report.pages) == 1
    assert report.pages[0].page_number == 0
    assert report.grade == "excellent"


# --------------------------------------------------------------------------
# MinerU bbox：结果 ↔ 原文对照的原料
# --------------------------------------------------------------------------


def test_mineru_bbox_is_normalized_to_unit_range():
    """MinerU 给绝对点值，要归一化到 0..1。

    实测这个 3.2.3 实例给的是绝对点值（`page_size: [595, 841]`，bbox
    `[77, 108, 257, 169]`）——不是 Middle JSON Schema 2.0 说的归一化值。
    """
    from pumice.plugins.mineru import _block_bbox, _page_size

    page = {"page_size": [595, 841]}
    size = _page_size(page)
    assert size == (595.0, 841.0)

    bbox = _block_bbox({"bbox": [77, 108, 257, 169]}, size)
    assert bbox is not None
    assert bbox.x0 == 77 / 595
    assert bbox.y0 == 108 / 841
    assert bbox.x1 == 257 / 595
    assert bbox.y1 == 169 / 841


def test_mineru_bbox_accepts_already_normalized_values():
    """Schema 2.0 规定 PDF 路径给归一化 bbox——两种都要认。"""
    from pumice.plugins.mineru import _block_bbox, _page_size

    size = _page_size({"page_size": [595, 841]})
    bbox = _block_bbox({"bbox": [0.1, 0.2, 0.3, 0.4]}, size)
    assert bbox is not None
    assert abs(bbox.x0 - 0.1) < 1e-9
    assert abs(bbox.y1 - 0.4) < 1e-9


def test_mineru_bbox_without_page_size_is_rejected_when_out_of_range():
    """没有页面尺寸就没法归一化绝对点值——超出 0..1 的要被丢掉。"""
    from pumice.plugins.mineru import _block_bbox

    assert _block_bbox({"bbox": [77, 108, 257, 169]}, None) is None


def test_mineru_bbox_missing_or_malformed_returns_none():
    from pumice.plugins.mineru import _block_bbox, _page_size

    size = _page_size({"page_size": [595, 841]})
    assert _block_bbox({}, size) is None
    assert _block_bbox({"bbox": [1, 2]}, size) is None
    assert _block_bbox({"bbox": ["a", "b", "c", "d"]}, size) is None
    assert _page_size({"page_size": [0, 841]}) is None
    assert _page_size({}) is None
