"""长稳探测台架的判定逻辑（NFR-ISO-5）。

台架本身的实跑依赖 psutil 与真实解析，比较慢；这里钉的是**判定逻辑**：
把泄漏信号（单调增长）与一次性开销（冷启动）分开，别让后者误报成前者。
"""

from __future__ import annotations

from pumice.bench.soak import (
    FD_GROWTH_LIMIT,
    RSS_GROWTH_LIMIT,
    ResourcePoint,
    SoakReport,
    _growth,
    _slope,
    _stable,
    check_gate,
)


def _report(**overrides: object) -> SoakReport:
    report = SoakReport(
        iterations=100,
        warmup=40,
        fd_baseline=100,
        fd_after=100,
        rss_baseline=100 * 1024 * 1024,
        rss_after=100 * 1024 * 1024,
    )
    for key, value in overrides.items():
        setattr(report, key, value)
    return report


def test_growth_is_relative_to_baseline() -> None:
    assert _growth(100, 105) == 0.05
    assert _growth(100, 95) < 0
    # 基线为 0 时不能算增长率（否则无穷大）。
    assert _growth(0, 10) == 0.0


def test_slope_detects_monotonic_growth() -> None:
    assert _slope([1.0, 2.0, 3.0, 4.0]) == 1.0
    assert _slope([4.0, 3.0, 2.0, 1.0]) == -1.0
    assert _slope([2.0, 2.0, 2.0, 2.0]) == 0.0
    assert _slope([1.0]) == 0.0


def test_stable_requires_small_relative_change() -> None:
    mib = 1024 * 1024
    stable = [
        ResourcePoint(10, 100, 100 * mib),
        ResourcePoint(20, 100, 100 * mib),
    ]
    assert _stable(stable) is True

    still_growing = [
        ResourcePoint(10, 100, 100 * mib),
        ResourcePoint(20, 100, 120 * mib),
    ]
    assert _stable(still_growing) is False
    # 少于两个点无法判断。
    assert _stable([ResourcePoint(10, 100, 100 * mib)]) is False


def test_flat_resources_pass_the_gate() -> None:
    report = _report(fd_growth=0.0, rss_growth=0.0, fd_slope=0.0, rss_slope=0.0)
    assert check_gate(report) == []


def test_growth_over_limit_fails_the_gate() -> None:
    report = _report(fd_growth=0.5, rss_growth=0.0, fd_slope=0.0, rss_slope=0.0)
    problems = check_gate(report)
    assert len(problems) == 1
    assert "fd" in problems[0]

    report = _report(fd_growth=0.0, rss_growth=0.2, fd_slope=0.0, rss_slope=0.0)
    problems = check_gate(report)
    assert len(problems) == 1
    assert "RSS" in problems[0]


def test_monotonic_trend_is_reported_even_under_the_limit() -> None:
    """单调增长即使总量还没超限也要报出来 —— 满额长稳会撞线。"""
    report = _report(fd_growth=0.01, rss_growth=0.0, fd_slope=0.5, rss_slope=0.0)
    problems = check_gate(report)
    assert any("单调增长" in p for p in problems)

    report = _report(
        fd_growth=0.0,
        rss_growth=0.01,
        fd_slope=0.0,
        rss_slope=2 * 1024 * 1024,
    )
    problems = check_gate(report)
    assert any("单调增长" in p for p in problems)


def test_growth_limits_match_the_nfr() -> None:
    """NFR-ISO-5 原文：fd 数与 RSS 增长都不超过 5%。"""
    assert FD_GROWTH_LIMIT == 0.05
    assert RSS_GROWTH_LIMIT == 0.05
