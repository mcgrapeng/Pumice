"""内核 stdio 单行 JSON 协议（ADR-004）。

请求与响应各占一行：JSON 字符串里换行被转义，因此按行读不会截断。
大结果不进管道，超过 `max_inline_bytes` 时落盘、只回传路径。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from pumice.schema import ParsedFile

DEFAULT_MAX_INLINE_BYTES = 1 << 20


@dataclass
class ParseRequest:
    plugin: str
    file_path: str
    format: str = ""
    max_inline_bytes: int = DEFAULT_MAX_INLINE_BYTES
    options: dict[str, Any] = field(default_factory=dict)
    skip_engines: tuple[str, ...] = ()

    def to_line(self) -> str:
        return json.dumps(
            {
                "op": "parse",
                "plugin": self.plugin,
                "file_path": self.file_path,
                "format": self.format,
                "max_inline_bytes": self.max_inline_bytes,
                "options": self.options,
                "skip_engines": list(self.skip_engines),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )

    @classmethod
    def from_line(cls, line: str) -> ParseRequest:
        payload = json.loads(line)
        return cls(
            plugin=payload["plugin"],
            file_path=payload["file_path"],
            format=payload.get("format") or "",
            max_inline_bytes=int(
                payload.get("max_inline_bytes", DEFAULT_MAX_INLINE_BYTES)
            ),
            options=payload.get("options") or {},
            skip_engines=tuple(payload.get("skip_engines") or ()),
        )


@dataclass
class ParseResponse:
    ok: bool
    result: ParsedFile | None = None
    result_path: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    engine_events: list[dict[str, str]] = field(default_factory=list)
    #: 路由遥测（research/15 §3.4）：tiers / pages / metrics。
    #: 只在非空时写入——老宿主读它时字段缺失就是空字典。
    route_meta: dict[str, Any] = field(default_factory=dict)

    def to_line(self) -> str:
        payload: dict[str, Any] = {"ok": self.ok}
        if self.result is not None:
            payload["result"] = self.result.model_dump(mode="json")
        if self.result_path is not None:
            payload["result_path"] = self.result_path
        if self.error_code is not None:
            payload["error_code"] = self.error_code
        if self.error_message is not None:
            payload["error_message"] = self.error_message
        if self.engine_events:
            payload["engine_events"] = self.engine_events
        if self.route_meta:
            payload["route_meta"] = self.route_meta
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_line(cls, line: str) -> ParseResponse:
        payload = json.loads(line)
        result = payload.get("result")
        return cls(
            ok=bool(payload.get("ok")),
            result=ParsedFile.model_validate(result) if result is not None else None,
            result_path=payload.get("result_path"),
            error_code=payload.get("error_code"),
            error_message=payload.get("error_message"),
            engine_events=list(payload.get("engine_events") or ()),
            route_meta=dict(payload.get("route_meta") or {}),
        )
