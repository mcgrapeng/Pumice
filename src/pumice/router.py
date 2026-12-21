"""按档位路由与逐页降级（ADR-005）。

选择逻辑与执行逻辑分离：路由器决定「哪一档补哪一页」，执行在插件里。
路由跑在内核子进程内——插件崩了或超时，仍由 ADR-001 的进程边界兜住。

两条规则：

- 文本层没拿到内容的页才升档，升上去的页用降级标记（ADR-005 逐页判定）。
- 转换器换了文档形态，页语义随之改变，不能按序混填——转换成功即重置页
  命名空间，整篇以新文档的页为准。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.base import EngineContext, FormatSpec, PageResult, Tier
from pumice.plugins.formats import FORMAT_BY_ID
from pumice.plugins.registry import PLUGINS, REJECTED, available
from pumice.schema import SCHEMA_VERSION, Diagnostics, ParsedFile

logger = logging.getLogger("pumice.router")


@dataclass
class RouteOutcome:
    result: ParsedFile
    events: list[dict[str, str]] = field(default_factory=list)
    error: ParseError | None = None


def route(
    data: bytes,
    format_id: str,
    plugin_hint: str = "",
    options: Mapping[str, Any] | None = None,
    skip: Sequence[str] = (),
) -> RouteOutcome:
    spec = FORMAT_BY_ID.get(format_id)
    if spec is None:
        raise ParseError("unsupported", f"不支持的文件类型 {format_id!r}")
    tiers = _tiers(spec, plugin_hint)

    events: list[dict[str, str]] = []
    warnings: list[str] = []
    filled: dict[int, PageResult] = {}
    page_plugin: dict[int, str] = {}
    produced: dict[str, int] = {}
    fallback: dict[int, PageResult] = {}
    escalated: set[int] = set()
    fallback_used: set[int] = set()
    extra_meta: dict[str, Any] = {}
    known_pages: int | None = None
    current = data
    current_format = format_id
    rendered = False
    tier0_attempted: str | None = None
    degraded_to: str | None = None
    degraded_reason: str | None = None
    escalation_plugin: str | None = None
    first_error: ParseError | None = None

    for tier_index, tier in enumerate(tiers):
        gap = _gaps(known_pages, filled)
        if gap == ():
            break
        if tier.converter:
            converted = _convert(
                tier.converter, current, current_format, options, events, warnings
            )
            if converted is None:
                continue
            current, current_format = converted
            filled.clear()
            page_plugin.clear()
            fallback.clear()
            escalated.clear()
            fallback_used.clear()
            known_pages = None
            rendered = True
            gap = None
        blocked: set[int] = set()
        for plugin_name in tier.plugins:
            plugin = PLUGINS.get(plugin_name)
            if plugin is None:
                # 被准入门禁拒掉的插件不是「缺失」——原因已经记在 REJECTED 里，
                # 报 plugin_missing 会误导排障（尤其 GPU 插件默认就是被拒的）。
                reason = REJECTED.get(plugin_name)
                if reason is not None:
                    events.append(_event(plugin_name, "rejected"))
                    warnings.append(f"plugin_rejected:{plugin_name}:{reason}")
                else:
                    warnings.append(f"plugin_missing:{plugin_name}")
                continue
            if plugin_name in skip:
                events.append(_event(plugin_name, "skipped"))
                warnings.append(f"circuit_open:{plugin_name}")
                continue
            if not available(plugin):
                events.append(_event(plugin_name, "unavailable"))
                warnings.append(
                    f"plugin_unavailable:{plugin_name}:{plugin.install_hint}"
                )
                continue
            if current_format not in plugin.formats:
                events.append(_event(plugin_name, "skipped"))
                continue
            if tier_index == 0:
                tier0_attempted = plugin_name
            gap = _gaps(known_pages, filled, blocked)
            if gap == ():
                break
            if tier_index > 0 and escalation_plugin is None:
                escalation_plugin = plugin_name
            ctx = EngineContext(
                format=current_format, options=options or {}, pages=gap
            )
            try:
                results = plugin.handler(current, ctx)
            except ParseError as exc:
                events.append(_event(plugin_name, _outcome_of(exc)))
                logger.warning(
                    "router.plugin_failed",
                    extra={"plugin": plugin_name, "format": current_format},
                )
                first_error = first_error or exc
                # 加密文档换引擎也没用——谁都读不了。继续降级只是白跑整条链，
                # 还会把「已加密」这个明确原因冲成笼统的「解析失败」。
                # 其余文档级错误（corrupt/unsupported/empty）仍要继续降级：
                # corrupt 可能只坏在某一页，unsupported 常常只表示「这个引擎
                # 缺能力/缺依赖」，换个引擎就能解（NFR-AVL-1 / NFR-AVL-8）。
                if exc.code == "encrypted":
                    raise
                continue
            except Exception as exc:
                events.append(_event(plugin_name, "failed"))
                logger.exception(
                    "router.plugin_crashed",
                    extra={"plugin": plugin_name, "format": current_format},
                )
                first_error = first_error or ParseError(
                    "plugin_error", f"{type(exc).__name__}: {exc}"
                )
                continue
            events.append(_event(plugin_name, "ok"))
            for result in results:
                if known_pages is None:
                    known_pages = result.page_number + 1
                else:
                    known_pages = max(known_pages, result.page_number + 1)
                warnings.extend(result.warnings)
                _merge_extra(extra_meta, result.extra)
                produced[plugin_name] = produced.get(plugin_name, 0) + len(result.blocks)
                if result.page_number in blocked or result.page_number in filled:
                    continue
                if not result.blocks:
                    if result.escalate:
                        blocked.add(result.page_number)
                        escalated.add(result.page_number)
                        if result.fallback_blocks:
                            fallback[result.page_number] = result
                    continue
                filled[result.page_number] = result
                escalated.discard(result.page_number)
                page_plugin[result.page_number] = plugin_name
                if tier_index > 0 and degraded_to is None:
                    degraded_to = plugin_name
                    degraded_reason = "render_ocr" if rendered else "page_escalated"

    for page, result in sorted(fallback.items()):
        if page in filled or not result.fallback_blocks:
            continue
        filled[page] = PageResult(
            page_number=page,
            blocks=result.fallback_blocks,
            engine_id=result.engine_id,
        )
        page_plugin[page] = result.engine_id or "fallback"
        fallback_used.add(page)
        warnings.append(f"ocr_fallback_text:{page}")

    blocks = []
    counts: dict[str, int] = {}
    for page in sorted(filled):
        blocks.extend(filled[page].blocks)
        name = page_plugin[page]
        counts[name] = counts.get(name, 0) + len(filled[page].blocks)
    primary = max(counts, key=lambda name: counts[name]) if counts else ""
    unfilled = escalated - set(filled)
    for page in sorted(unfilled):
        warnings.append(f"page_unfilled:{page}")
    degraded = bool(degraded_to) or bool(unfilled) or bool(fallback_used)
    if degraded and degraded_to is None:
        degraded_to = escalation_plugin
        degraded_reason = "render_ocr" if rendered else "page_escalated"
    degraded_from = _degraded_from(tiers, produced, tier0_attempted) if degraded else None

    diagnostics = Diagnostics(
        degraded=degraded,
        degraded_from=degraded_from,
        degraded_to=degraded_to,
        degraded_reason=degraded_reason,
        warnings=warnings,
    )
    extra = dict(extra_meta)
    extra.update(
        {
            "engine__primary": primary,
            "engine__pages": {str(page): page_plugin[page] for page in sorted(page_plugin)},
        }
    )
    result = ParsedFile(
        schema_version=SCHEMA_VERSION,
        content=blocks,
        diagnostics=diagnostics,
        extra=extra,
    )
    # 全档位都没产出内容：把第一个引擎错误带出去，事件不丢（宿主要喂熔断）
    error = first_error if not blocks else None
    return RouteOutcome(result=result, events=events, error=error)


def _tiers(spec: FormatSpec, plugin_hint: str) -> tuple[Tier, ...]:
    if not plugin_hint:
        return spec.tiers
    plugin = PLUGINS.get(plugin_hint)
    if plugin is None:
        raise ParseError("unsupported", f"未注册的插件 {plugin_hint!r}")
    if spec.format_id not in plugin.formats:
        raise ParseError("unsupported", f"插件 {plugin_hint!r} 不支持 {spec.format_id}")
    return (Tier(plugins=(plugin_hint,)),)


def _gaps(
    known_pages: int | None,
    filled: Mapping[int, PageResult],
    blocked: set[int] | None = None,
) -> tuple[int, ...] | None:
    """待补的页。页数未知返回 None（= 全部页），没有待补的页返回空元组。"""
    if known_pages is None:
        return None
    skip = blocked or set()
    return tuple(page for page in range(known_pages) if page not in filled and page not in skip)


def _merge_extra(target: dict[str, Any], incoming: Mapping[str, Any] | None) -> None:
    """合并插件扩展字段：只收白名单前缀，列表追加、字典浅合并。"""
    if not incoming:
        return
    for key, value in incoming.items():
        if not key.startswith(("pumice__", "engine__")):
            continue
        if key not in target:
            target[key] = list(value) if isinstance(value, list) else dict(value) if isinstance(value, dict) else value
        elif isinstance(target[key], list) and isinstance(value, list):
            target[key].extend(value)
        elif isinstance(target[key], dict) and isinstance(value, Mapping):
            target[key].update(value)
        else:
            target[key] = value


def _convert(
    name: str,
    data: bytes,
    format_id: str,
    options: Mapping[str, Any] | None,
    events: list[dict[str, str]],
    warnings: list[str],
) -> tuple[bytes, str] | None:
    plugin = PLUGINS.get(name)
    if plugin is None or plugin.converter is None:
        events.append(_event(name, "unavailable"))
        warnings.append(f"converter_missing:{name}")
        return None
    if not available(plugin):
        events.append(_event(name, "unavailable"))
        warnings.append(f"plugin_unavailable:{name}:{plugin.install_hint}")
        return None
    ctx = EngineContext(format=format_id, options=options or {})
    try:
        converted = plugin.converter(data, ctx)
    except ParseError:
        events.append(_event(name, "failed"))
        logger.warning("router.converter_failed", extra={"plugin": name})
        return None
    except Exception:
        events.append(_event(name, "failed"))
        logger.exception("router.converter_crashed", extra={"plugin": name})
        return None
    events.append(_event(name, "ok"))
    return converted, plugin.output_format or format_id


def _event(plugin: str, outcome: str) -> dict[str, str]:
    return {"plugin": plugin, "outcome": outcome}


def _outcome_of(exc: ParseError) -> str:
    """引擎说"这个我处理不了"是配置问题，不是引擎故障——不计入熔断。"""
    return "unavailable" if exc.code == "unsupported" else "failed"


def _degraded_from(
    tiers: tuple[Tier, ...],
    produced: Mapping[str, int],
    tier0_attempted: str | None,
) -> str | None:
    """降级前是谁在管这份文档：优先取第一档里产出最多的那个。"""
    names = set(tiers[0].plugins)
    tier0 = {name: count for name, count in produced.items() if name in names}
    if tier0:
        return max(tier0, key=lambda name: tier0[name])
    return tier0_attempted or (tiers[0].plugins[0] if tiers[0].plugins else None)
