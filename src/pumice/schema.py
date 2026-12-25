"""Pumice Core Schema 1.0.0 —— 唯一对外格式（ADR-003）。

坐标口径：0..1 归一化、左上原点（research/09 §二 X11）。页序并存两种：
`page_number` 0 基、`page_label` 1 基或文档自带标签。表格主形式是 HTML，
Markdown 只作派生视图。
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SCHEMA_VERSION = "2.0.0"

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
    {
        "version": "1.2.0",
        "date": "2026-12-24",
        "changes": (
            "只增可选枚举值：ContentOrigin 补 endnote / comment / notes。"
            "此前 Office 侧只能把尾注、批注、演讲者备注混压在 footnote 一个槽位"
            "（research/16 §2.4-1），消费方按 origin 过滤注释时会一并捞到演讲者备注。"
            "新增值只在有对应来源时产出，既有消费方的 8 值逻辑不受影响。"
        ),
    },
    {
        "version": "2.0.0",
        "date": "2026-12-25",
        "changes": (
            "**改语义**：`char_basis` 从「计量单位」改回 research/02 §1.8 定义的"
            "「偏移基底标识」。此前实现填的是单位 `utf16`，而单位从不变化——"
            "真正的分歧在基底：各插件的 char_start 相对的东西根本不同（源文件 / "
            "块文本拼接序列 / 页内从零），消费方拿到偏移无法判断它指哪里。"
            "单位另设 `char_unit`（恒为 `utf16`）。"
            ""
            "新增基底凭据 `char_basis_length` / `char_basis_sha256`：消费方比对"
            "确认自己手里的基底与解析时一致，长度不等即偏移不可用（02 §5.1）。"
            "ADR-003:92 与 ADR-011:131 早已把这两个字段列进 schema，此前是实现缺失。"
        ),
    },
)

_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")

# 偏移基底（research/02 §1.8 的 `char_basis`）。
#
# **单位与基底是两件事**：`char_unit` 说「按什么数」（UTF-16 码元，恒定），
# `char_basis` 说「相对什么数」。此前实现把单位填进了 `char_basis`，于是
# `char_start=100` 到底指源文件第 100 个码元、还是第 5 个块的第 100 个码元，
# 消费方无从分辨——凭据也失去意义（长度对得上不代表基底相同）。
CharBasis = Literal[
    # 偏移是源文件里的位置：`text[start:end]` 能取回块文本。
    # 生产者：plain-text、markdown（按行累加）。
    "source_text",
    # 偏移是**块文本拼接序列**的位置：块按序用 `\n` 连接，`basis[start:end]`
    # 能取回块文本，但**源文件里没有这个位置**（标记、空白、表格 HTML 都丢了）。
    # 生产者：html / xml / mhtml / office-docx / office-pptx / pdf_blocks /
    # pdf-inspector / mineru / mineru_v2。
    "parsed_blocks",
    # 偏移是**单页/单块内**的位置，每页从 0 重新开始：只能在本页文本内取回。
    # 生产者：pdf-text / pdftotext / tesseract / rapidocr。
    "page_text",
]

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
    # 1.2.0 新增：与脚注/正文区分开的独立来源槽位。
    # `endnote`（尾注）与 `footnote` 在文档里是两套部件（endnotes.xml / footnotes.xml），
    # 合并会让消费方分不清「页底注」与「文末注」；`comment`（批注）与 `notes`
    # （PPTX 演讲者备注）语义上都不是注释引用，压进 footnote 会把演示文稿的
    # 备注混进 RAG 的引用注释区。
    "endnote",
    "comment",
    "notes",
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


def _check_char_span(block: Any) -> None:
    """`char_start` / `char_end` / 基底 / 凭据的一致性（TextBlock 与 TableBlock 共用）。

    「给了偏移就必须给基底」是这次改语义的核心：没有基底的偏移是**不可用**的
    ——消费方拿着 `char_start=100` 不知道它相对什么，无从校验也无法取回。
    此前 `char_basis` 填单位时这个约束没有意义（单位恒为 utf16），现在它成了
    真约束，所以从「可选」收紧成「有偏移必有基底」。
    """
    if (block.char_start is None) != (block.char_end is None):
        raise ValueError("char_start 与 char_end 必须同时给出")
    if (
        block.char_start is not None
        and block.char_end is not None
        and block.char_end < block.char_start
    ):
        raise ValueError("char_end 不得小于 char_start")
    if block.char_start is not None and block.char_basis is None:
        raise ValueError("给了 char_start 就必须给 char_basis——没有基底的偏移不可用")
    if (block.char_basis_length is None) != (block.char_basis_sha256 is None):
        raise ValueError("char_basis_length 与 char_basis_sha256 必须同时给出")
    if block.char_basis_length is not None and block.char_basis is None:
        raise ValueError("给了基底凭据就必须给 char_basis")


class TextBlock(Block):
    type: Literal["text"] = "text"
    text: str
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    char_unit: Literal["utf16"] | None = Field(
        default=None, description="字符偏移的计量单位。恒为 utf16（UTF-16 码元）。"
    )
    char_basis: CharBasis | None = Field(
        default=None,
        description=(
            "偏移的**基底**——char_start/char_end 相对什么算。"
            "source_text=源文件；parsed_blocks=块文本拼接序列；page_text=单页内从零。"
        ),
    )
    char_basis_length: int | None = Field(
        default=None,
        ge=0,
        description=(
            "基底凭据：基底的 UTF-16 码元长度。消费方比对——与自己的基底长度"
            "不等即偏移不可用（research/02 §5.1）。"
        ),
    )
    char_basis_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="基底凭据：基底 UTF-16 字节的 SHA-256（小写十六进制）。",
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
        _check_char_span(self)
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
    char_unit: Literal["utf16"] | None = Field(
        default=None, description="字符偏移的计量单位。恒为 utf16（UTF-16 码元）。"
    )
    char_basis: CharBasis | None = Field(
        default=None,
        description=(
            "偏移的**基底**——char_start/char_end 相对什么算。"
            "source_text=源文件；parsed_blocks=块文本拼接序列；page_text=单页内从零。"
        ),
    )
    char_basis_length: int | None = Field(
        default=None,
        ge=0,
        description="基底凭据：基底的 UTF-16 码元长度。长度不等即偏移不可用。",
    )
    char_basis_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="基底凭据：基底 UTF-16 字节的 SHA-256（小写十六进制）。",
    )
    content_origin: ContentOrigin = Field(
        default="table",
        description="内容来源分类。ADR-003 核心字段，RAG chunk 切分的基本判据。",
    )

    @model_validator(mode="after")
    def _span(self) -> TableBlock:
        _check_char_span(self)
        return self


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
