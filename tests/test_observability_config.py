"""指标面板与告警规则（NFR-OBS-6/7、ADR-010）。

验收要断言两件事：质量指标在面板与告警规则里都存在（与错误率同等地位），以及
告警体可被程序消费。规则与 dashboard 必须是仓库里的文件，不是点击出来的配置。
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from prometheus_client import Counter, Gauge, Histogram

import pumice.observability as obs

CONFIG = Path(__file__).resolve().parent.parent / "config" / "observability"
DASHBOARD = CONFIG / "dashboard.json"
ALERTS = CONFIG / "alerts.yml"

# ADR-010「指标清单」八条。前四条是质量指标，后四条是服务面。
QUALITY_METRICS = (
    "parse_empty_ratio",
    "text_cjk_garble_ratio",
    "page_continuity_break_total",
    "parse_degraded_ratio",
)
SERVICE_METRICS = (
    "parse_duration_seconds",
    "parse_error_total",
    "engine_circuit_state",
    "truncated_total",
)
REQUIRED_METRICS = QUALITY_METRICS + SERVICE_METRICS


def _alerts() -> list[dict]:
    groups = yaml.safe_load(ALERTS.read_text(encoding="utf-8"))["groups"]
    return [rule for group in groups for rule in group["rules"]]


def _panel_exprs() -> list[str]:
    dashboard = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    return [
        target["expr"]
        for panel in dashboard["panels"]
        for target in panel.get("targets", [])
    ]


def _declared_metrics() -> set[str]:
    """代码里声明的指标名，Counter 的 `_total` 后缀按 exposition 还原。"""
    names: set[str] = set()
    for value in vars(obs).values():
        if isinstance(value, Counter):
            names.add(f"{value._name}_total")
        elif isinstance(value, (Gauge, Histogram)):
            names.add(value._name)
    return names


def test_dashboard_and_alerts_are_parseable():
    assert json.loads(DASHBOARD.read_text(encoding="utf-8"))["panels"]
    assert _alerts()


def test_every_required_metric_exists_in_code():
    """规则引用的指标名不许漂移——ADR-010 写的 `circuit_breaker_state` 就对不上代码。"""
    missing = set(REQUIRED_METRICS) - _declared_metrics()
    assert not missing, f"面板/规则引用了代码里不存在的指标：{sorted(missing)}"


def test_every_required_metric_has_an_alert_rule():
    covered = {rule["annotations"]["metric"] for rule in _alerts()}
    missing = set(REQUIRED_METRICS) - covered
    assert not missing, f"缺告警规则的指标：{sorted(missing)}"


def test_every_required_metric_has_a_dashboard_panel():
    exprs = " ".join(_panel_exprs())
    missing = {name for name in REQUIRED_METRICS if name not in exprs}
    assert not missing, f"面板里没有的指标：{sorted(missing)}"


def test_quality_metrics_stand_on_the_same_footing_as_error_rate():
    """NFR-OBS-6：质量指标与错误率同等地位——同在一等面板区，都有自己的告警规则。"""
    dashboard = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    quality_row = next(p for p in dashboard["panels"] if p.get("title", "").startswith("解析质量"))
    exprs = " ".join(
        target["expr"] for panel in dashboard["panels"] for target in panel.get("targets", [])
    )
    alert_metrics = {rule["annotations"]["metric"] for rule in _alerts()}

    assert quality_row["collapsed"] is False, "质量指标不能折叠起来"
    for name in QUALITY_METRICS:
        assert name in exprs
        assert name in alert_metrics
    assert "parse_error_total" in alert_metrics


def test_alert_payloads_are_machine_readable():
    """NFR-OBS-7：值班系统取 metric 与 threshold 字段，不解析 summary 文本。"""
    for rule in _alerts():
        annotations = rule["annotations"]
        assert annotations["metric"] in REQUIRED_METRICS, rule["alert"]
        assert float(annotations["threshold"]) >= 0
        assert annotations["summary"]


def test_alert_threshold_matches_the_dashboard():
    """面板画的红线与告警阈值必须同值，否则看图和收告警结论不一致。"""
    dashboard = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    thresholds: dict[str, set[float]] = {}
    for panel in dashboard["panels"]:
        for target in panel.get("targets", []):
            steps = panel.get("fieldConfig", {}).get("defaults", {}).get("thresholds", {}).get(
                "steps", []
            )
            for step in steps:
                if step.get("value") is None:
                    continue
                for name in REQUIRED_METRICS:
                    if name in target["expr"]:
                        thresholds.setdefault(name, set()).add(float(step["value"]))

    for rule in _alerts():
        metric = rule["annotations"]["metric"]
        if metric not in thresholds:
            continue
        assert float(rule["annotations"]["threshold"]) in thresholds[metric], rule["alert"]


def test_empty_result_alert_matches_the_adr_threshold():
    """ADR-010 决策 3：空结果率告警取 06 §七 建议的「连续窗口 > 1%」。"""
    rule = next(r for r in _alerts() if r["annotations"]["metric"] == "parse_empty_ratio")

    assert float(rule["annotations"]["threshold"]) == 0.01
    assert rule["for"] == "10m"
    assert rule["labels"]["severity"] == "critical"


def test_garble_alert_matches_the_output_gate():
    """乱码阈值与出口断言 `garble_ceiling` 同源，两处口径不许分叉。"""
    import inspect

    from pumice.quality import check_result

    ceiling = inspect.signature(check_result).parameters["garble_ceiling"].default
    rule = next(r for r in _alerts() if r["annotations"]["metric"] == "text_cjk_garble_ratio")

    assert float(rule["annotations"]["threshold"]) == ceiling


def test_no_tenant_label_in_metric_series():
    """ADR-007 / ADR-010 决策 7：tenant_id 不进时序标签，否则时序数随租户数膨胀。"""
    for value in vars(obs).values():
        if isinstance(value, (Counter, Gauge, Histogram)):
            assert "tenant_id" not in value._labelnames, value._name
