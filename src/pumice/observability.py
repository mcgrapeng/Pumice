"""可观测性最小集（ADR-010）。

Prometheus 指标 + OTel trace + 结构化日志。解析质量指标（空结果率、乱码率、
跨页连续性、降级率）是一等指标，直接进面板与告警规则，不是日志字段。

默认零出网：OTLP 端点不配置就不导出任何 span（NFR-OFF-6）。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# 指标标签白名单。tenant_id 不进时序标签（ADR-010 决策 7）：租户归属由
# exemplar 与结构化日志承载，否则时序数随租户数线性膨胀。
parse_duration_seconds = Histogram(
    "parse_duration_seconds",
    "单次解析耗时（秒）",
    ["format", "engine", "degraded"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120),
)
parse_error_total = Counter(
    "parse_error_total",
    "解析失败计数，按错误分类",
    ["format", "error_class"],
)
parse_empty_ratio = Gauge(
    "parse_empty_ratio",
    "终态成功但零内容的占比",
    ["format", "engine"],
)
text_cjk_garble_ratio = Gauge(
    "text_cjk_garble_ratio",
    "乱码标记占输出字符数的比例",
    ["format", "engine", "page_class"],
)
page_continuity_break_total = Counter(
    "page_continuity_break_total",
    "跨页连续性断裂计数",
    ["break_type", "format"],
)
parse_degraded_ratio = Gauge(
    "parse_degraded_ratio",
    "降级占比",
    ["format", "engine", "reason"],
)
truncated_total = Counter(
    "truncated_total",
    "截断次数",
    ["format", "limit_id"],
)
task_queue_depth = Gauge("task_queue_depth", "队列中未终结的任务数")
task_wait_seconds = Histogram(
    "task_wait_seconds",
    "入队到开始执行的等待时长（秒）",
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
engine_circuit_state = Gauge(
    "engine_circuit_state",
    "引擎熔断状态：0=closed 1=half_open 2=open",
    ["engine", "format"],
)
engine_decision_total = Counter(
    "engine_decision_total",
    "预路由决策计数：按格式、选中引擎与规则原因（ADR-017）",
    ["format", "engine", "reason"],
)
tasks_total = Counter("tasks_total", "任务终态计数", ["status"])
auth_denied_total = Counter(
    "auth_denied_total", "认证失败计数", ["reason"]
)


class JsonFormatter(logging.Formatter):
    """结构化日志。字段与 NFR-OBS-2 对齐：request_id / file_id / format /
    engine / warnings / duration。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
            + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for key in (
            "request_id",
            "tenant_id",
            "task_id",
            "file_id",
            "format",
            "engine",
            "warnings",
            "duration",
            "status",
            "error_code",
            "error_detail",
        ):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: str | None = None) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level or os.environ.get("PUMICE_LOG_LEVEL", "INFO"))


def setup_tracing(service_name: str, endpoint: str | None = None) -> None:
    """端点为空则不导出任何 span——默认不出网（NFR-OFF-6）。

    `PUMICE_TRACING=1` 强制开启（测试用 `InMemorySpanExporter` 验 span 树时
    不需要真端点）；端点为空且未强制开启时是零开销 no-op。
    """
    if not endpoint and os.environ.get("PUMICE_TRACING") != "1":
        return
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:  # pragma: no cover - OTel 为可选依赖
        logging.getLogger("pumice.otel").warning("OTel 组件缺失，跳过 trace 导出")
        return

    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name})
    )
    if endpoint:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter,
        )

        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint))
        )
    trace.set_tracer_provider(provider)


#: 根包名。span 名与属性都用 `pumice.*` 命名空间（对齐 xberg 的 `xberg.*`）。
_TRACER_NAME = "pumice"


def get_tracer() -> Any:
    """取一个 tracer。OTel 未启用时返回 no-op tracer，调用方不需要判空。"""
    try:
        from opentelemetry import trace
    except ImportError:  # pragma: no cover - OTel 为可选依赖
        return _NullTracer()
    return trace.get_tracer(_TRACER_NAME)


class _NullSpan:
    """no-op span：不配端点时不建对象、不写日志。"""

    def __enter__(self) -> _NullSpan:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def set_attribute(self, key: str, value: object) -> None:
        return None

    def record_exception(self, exc: BaseException) -> None:
        return None


class _NullTracer:
    def start_as_current_span(self, name: str, **kwargs: Any) -> _NullSpan:
        return _NullSpan()


def span(name: str, **attributes: Any) -> Any:
    """开一个 span 的上下文管理器（NFR-OBS-1）。

    - OTel 没启用（无端点且未强制开启）时返回 `_NullSpan`，热路径零开销；
    - 否则 `start_as_current_span(name, attributes=...)`，属性值里 None 被丢弃；
    - 异常自动记录 exception 并置 ERROR 状态（OTel 语义）。
    """
    tracer = get_tracer()
    attrs = {key: value for key, value in attributes.items() if value is not None}
    try:
        return tracer.start_as_current_span(name, attributes=attrs)
    except Exception:  # noqa: BLE001 - 遥测失败不能影响解析
        return _NullSpan()


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
