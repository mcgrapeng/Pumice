"""Core Schema 契约校验。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from pumice.schema import SCHEMA_VERSION, BBox, ParsedFile, TextBlock


def test_schema_version_is_required():
    with pytest.raises(ValidationError):
        ParsedFile(content=[])


@pytest.mark.parametrize("version", ["1.0", "v1.0.0", "1.0.0-rc1", ""])
def test_schema_version_must_be_semver(version):
    with pytest.raises(ValidationError):
        ParsedFile(schema_version=version, content=[])


def test_schema_version_roundtrip():
    result = ParsedFile(
        schema_version=SCHEMA_VERSION, content=[TextBlock(page_number=0, text="hi")]
    )
    restored = ParsedFile.model_validate_json(result.model_dump_json())
    assert restored.schema_version == SCHEMA_VERSION
    assert restored.content[0].text == "hi"


def test_schema_version_is_pinned_to_the_declared_history():
    """版本号必须落在变更史里。

    ADR-003 §3.5 要求「变更史与 schema 定义同处」——版本号变了却没记进
    历史，等于悄悄改契约。这条断言让「改版本号」必须同时更新历史表。
    """
    from pumice.schema import SCHEMA_HISTORY

    versions = [entry["version"] for entry in SCHEMA_HISTORY]
    assert SCHEMA_VERSION in versions
    # 历史表按版本排序，最新的一条就是当前版本
    assert versions[-1] == SCHEMA_VERSION


def test_heading_level_requires_title_origin():
    """给了标题层级就必须标成标题——两个字段不能各说各话。"""
    with pytest.raises(ValidationError):
        TextBlock(page_number=0, text="x", heading_level=2, content_origin="body")
    ok = TextBlock(page_number=0, text="x", heading_level=2, content_origin="title")
    assert ok.heading_level == 2


def test_heading_level_is_bounded():
    with pytest.raises(ValidationError):
        TextBlock(page_number=0, text="x", heading_level=7, content_origin="title")
    with pytest.raises(ValidationError):
        TextBlock(page_number=0, text="x", heading_level=0, content_origin="title")


def test_bbox_is_normalized_and_ordered():
    with pytest.raises(ValidationError):
        BBox(x0=0.0, y0=0.0, x1=1.5, y1=1.0)
    with pytest.raises(ValidationError):
        BBox(x0=0.5, y0=0.0, x1=0.1, y1=1.0)


def test_page_number_is_zero_based():
    with pytest.raises(ValidationError):
        TextBlock(page_number=-1, text="x")
