"""插件契约（ADR-002 / ADR-005）。

插件 = 一个格式族的一档能力：吃字节、吐逐页内容块。逐页产出是「降级按页
判定」的前提——同一文件的不同页可以由不同插件产出（ADR-005 决策 2）。

插件之间不互相 import，只能经注册表发现彼此（ADR-002 决策）。插件名同时
就是 ADR-005 说的 engine_id。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pumice.plugins.signals import DocumentSignals
from pumice.schema import ContentBlock


@dataclass(frozen=True)
class EngineContext:
    """一次插件调用的输入。

    `pages` 是本次要处理的页（0 基）；None 表示全部页——页数未知时用它。
    `format` 是当前文档的格式 id，转换器会改变它。
    """

    format: str
    options: Mapping[str, Any] = field(default_factory=dict)
    pages: tuple[int, ...] | None = None


@dataclass(frozen=True)
class PageResult:
    """一页的产出。

    `blocks` 为空表示这页没拿到内容，需要升档。`escalate=True` 表示引擎
    明确判定这页应由更高档位处理（如同文件里的扫描页），同档后续插件不要
    再抢这一页；`fallback_blocks` 是升档失败时的最佳努力文本。

    `truncate_reasons` 是本页内容被截断的原因（如 `xlsx_table_truncated_shape`）。
    与 `warnings` 分开：警告是给人看的字符串，截断是**结构化的诚实上报**
    （baseline `mark_truncated` 语义）——路由汇总进 `Diagnostics.truncated`。
    """

    page_number: int
    blocks: tuple[ContentBlock, ...] = ()
    engine_id: str = ""
    escalate: bool = False
    fallback_blocks: tuple[ContentBlock, ...] = ()
    warnings: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)
    truncate_reasons: tuple[str, ...] = ()


Handler = Callable[[bytes, EngineContext], list[PageResult]]
Converter = Callable[[bytes, EngineContext], bytes]
ProbeFn = Callable[[bytes, EngineContext], DocumentSignals | None]


@dataclass(frozen=True)
class PluginSpec:
    """插件元数据（ADR-002 契约）。

    `formats` 是这个插件能处理的格式 id；转换器用 `output_format` 声明它
    产出的格式，路由据此把后续档位切到新文档上。

    `egress` 是运行期外呼面，None 表示没声明——加载点会拒收（NFR-SEC-12）。
    `exception` 标记这是非白名单组件，只能走例外通道（ADR-009）。
    `local_service` 声明这个插件要连的本机常驻服务（如 GPU OCR 服务）。
    本机 IPC 不是出网外呼，气隙模式下允许；`egress` 仍管真正的出网面。

    能力描述组（ADR-016，全部有默认值——旧插件不声明也能加载）：
    `capabilities` 是受控词表内该引擎擅长的事；`cost_class` 是代价档位；
    `page_select` 声明 `ctx.pages` 的语义（none / span / exact）；
    `protocol` 是外部服务协议标识；`probe` 是只做轻量分类、不产出内容块的
    预路由探针（ADR-017 消费）。
    """

    name: str
    formats: frozenset[str]
    license_id: str
    handler: Handler | None = None
    converter: Converter | None = None
    version: str = "1"
    dependencies: tuple[str, ...] = ()
    requires_external: tuple[str, ...] = ()
    requires_gpu: bool = False
    egress: tuple[str, ...] | None = None
    local_service: tuple[str, ...] = ()
    exception: bool = False
    encrypted: bool = False
    resource_limits: Mapping[str, int] = field(default_factory=dict)
    install_hint: str = ""
    output_format: str = ""
    capabilities: frozenset[str] = frozenset()
    cost_class: str = "standard"
    page_select: str = "none"
    protocol: str = ""
    probe: ProbeFn | None = None


@dataclass(frozen=True)
class Tier:
    """一档能力。

    同档内的插件是同一能力的多个实现，按序试；跨档才升档（ADR-005）。
    `converter` 是进入本档前要跑的转换器（如 LibreOffice 渲染）。
    """

    plugins: tuple[str, ...]
    converter: str | None = None


@dataclass(frozen=True)
class FormatSpec:
    """一个格式的降级链：档位从高保真到低保真依次尝试（ADR-002 引擎解耦）。

    `magic` 是内容校验用的魔数前缀（任一命中即可）；空表示该格式是文本类，
    不做内容校验。压缩容器格式（OOXML / ODF / EPUB）用 `verify` 校验容器
    结构——它们共用 ZIP 外壳，只有内部结构能区分。
    """

    format_id: str
    extensions: tuple[str, ...]
    mime_types: tuple[str, ...]
    tiers: tuple[Tier, ...]
    magic: tuple[bytes, ...] = ()
    verify: Callable[[bytes], bool] | None = None
