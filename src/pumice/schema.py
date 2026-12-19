"""Pumice Core Schema 1.0.0 —— 唯一对外格式（ADR-003）。

坐标口径：0..1 归一化、左上原点（research/09 §二 X11）。页序并存两种：
`page_number` 0 基、`page_label` 1 基或文档自带标签。表格主形式是 HTML，
Markdown 只作派生视图。
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SCHEMA_VERSION = "1.1.0"

# 变更史（ADR-003 §3.5：与 schema 定义同处）。
# semver 语义：major = 改语义/删字段/改坐标或页码口径；minor = 只增可选
# 字段、带默认值；patch = 文档与描述修正，不改 wire 形状。
SCHEMA_HISTORY: tuple[dict[str, object], ...] = (
    {
        "version": "1.0.0",
        "date": "2026-12-05",
        "changes": "首版冻结：content / diagnostics / extra 三段结构与 text/table/image 三种块类型。",
    },
    {
        "version": "1.1.0",
        "date": "2026-12-20",
        "changes": (
            "只增可选字段：TextBlock 与 TableBlock 补 heading_level 与 content_origin"
            "（ADR-003 字段表早已把这两项列为核心字段，此前是实现落后）。"
            "为支持 Markdown 结构保真：标题层级、列表项、代码块、表格分类。"
        ),
    },
)

_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")

# 内容来源分类（ADR-003 核心字段 `content_origin`）。
# 标题与正文分开，是 RAG chunk 切分与「跳过导航区」的基本判据（X9）。
ContentOrigin = Literal[
    "body",
    "title",
    "list",
    "table",
    "header",
    "footer",
    "footnote",
    "code",
]


class BBox(BaseModel):
    """归一化矩形，取值 0..1，左上原点。"""

    x0: float = Field(ge=0.0, le=1.0)
    y0: float = Field(ge=0.0, le=1.0)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _ordered(self) -> BBox:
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
    heading_level: int | None = Field(
        default=None,
        ge=1,
        le=6,
        description="标题层级（1=一级标题）；非标题块为 None。ADR-003 核心字段。",
    )
    content_origin: ContentOrigin = Field(
        default="body",
        description="内容来源分类。ADR-003 核心字段，RAG chunk 切分的基本判据。",
    )

    @model_validator(mode="after")
    def _span(self) -> TextBlock:
        if (self.char_start is None) != (self.char_end is None):
            raise ValueError("char_start 与 char_end 必须同时给出")
        if (
            self.char_start is not None
            and self.char_end is not None
            and self.char_end < self.char_start
        ):
            raise ValueError("char_end 不得小于 char_start")
        if self.heading_level is not None and self.content_origin != "title":
            # 标题层级与「是标题」必须一致——否则消费方按 content_origin
            # 过滤导航区时会漏掉标题，或按 heading_level 误判正文。
            raise ValueError("给了 heading_level 就必须是 content_origin='title'")
        return self


class TableBlock(Block):
    type: Literal["table"] = "table"
    html: str = Field(description="表格的无损主表示（ADR-003）")
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    char_basis: Literal["utf16"] | None = Field(
        default=None, description="字符偏移的计量基准"
    )
    content_origin: ContentOrigin = Field(
        default="table",
        description="内容来源分类。ADR-003 核心字段，RAG chunk 切分的基本判据。",
    )


class ImageBlock(Block):
    type: Literal["image"] = "image"
    caption: str | None = None
    image_id: str | None = None


ContentBlock = Annotated[
    TextBlock | TableBlock | ImageBlock, Field(discriminator="type")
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
