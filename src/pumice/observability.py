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
    """端点为空则不导出任何 span——默认不出网（NFR-OFF-6）。"""
    if not endpoint:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:  # pragma: no cover - OTel 为可选依赖
        logging.getLogger("pumice.otel").warning("OTel 组件缺失，跳过 trace 导出")
        return

    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name})
    )
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
