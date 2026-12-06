"""Pumice Core Schema 1.0.0 —— 唯一对外格式（ADR-003）。

坐标口径：0..1 归一化、左上原点（research/09 §二 X11）。页序并存两种：
`page_number` 0 基、`page_label` 1 基或文档自带标签。表格主形式是 HTML，
Markdown 只作派生视图。
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field, field_validator, model_validator

SCHEMA_VERSION = "1.0.0"

_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class BBox(BaseModel):
    """归一化矩形，取值 0..1，左上原点。"""

    x0: float = Field(ge=0.0, le=1.0)
    y0: float = Field(ge=0.0, le=1.0)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _ordered(self) -> "BBox":
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("bbox 需满足 x0 <= x1 且 y0 <= y1")
        return self


class Block(BaseModel):
    """内容块的公共部分。"""

    page_number: int = Field(ge=0, description="0 基页序号")
    page_label: str | None = Field(default=None, description="文档自带的页码标签，如 'iv'")
    bbox: BBox | None = None


class TextBlock(Block):
    type: Literal["text"] = "text"
    text: str
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    char_basis: Literal["utf16"] | None = Field(
        default=None, description="字符偏移的计量基准"
    )

    @model_validator(mode="after")
    def _span(self) -> "TextBlock":
        if (self.char_start is None) != (self.char_end is None):
            raise ValueError("char_start 与 char_end 必须同时给出")
        if (
            self.char_start is not None
            and self.char_end is not None
            and self.char_end < self.char_start
        ):
            raise ValueError("char_end 不得小于 char_start")
        return self


class TableBlock(Block):
    type: Literal["table"] = "table"
    html: str = Field(description="表格的无损主表示（ADR-003）")


class ImageBlock(Block):
    type: Literal["image"] = "image"
    caption: str | None = None
    image_id: str | None = None


ContentBlock = Annotated[
    Union[TextBlock, TableBlock, ImageBlock], Field(discriminator="type")
]


class Diagnostics(BaseModel):
    """降级 / 截断 / 告警 / 空结果的统一出口（ADR-003、NFR-CMP-5）。

    这些信息不再散落成平铺字段——消费方读一处即可。
    """

    degraded: bool = False
    degraded_from: str | None = None
    degraded_to: str | None = None
    degraded_reason: str | None = None
    truncated: bool = False
    truncate_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    empty: bool = False


class ParsedFile(BaseModel):
    """一次解析的完整结果。"""

    schema_version: str = Field(description="Core Schema 版本，semver，必填")
    content: list[ContentBlock]
    diagnostics: Diagnostics = Field(default_factory=Diagnostics)
    extra: dict[str, Any] = Field(
        default_factory=dict, description="受控扩展命名空间，白名单前缀 pumice__/engine__"
    )

    @field_validator("schema_version")
    @classmethod
    def _semver(cls, value: str) -> str:
        if not _SEMVER.match(value):
            raise ValueError(f"schema_version 必须是 semver，收到 {value!r}")
        return value
