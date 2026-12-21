"""长稳探测台架（NFR-ISO-5）。

NFR 原文：连续 10000 次解析后，进程 fd 数、RSS 不增长超过 5%。

这是 ADR-001「每任务一进程」架构决策的验收依据 —— 泄漏随进程回收是它的结构性
优势，若这个优势不成立，说明进程边界的管理有洞（fd 没关、管道没回收、结果对象
没释放），架构的代价就白付了。

本台架测**服务进程**（父进程）的 fd 数与 RSS：
- 子进程侧任务结束即回收，是 ADR-001 的结构性保障，不需要逐次断言；
- 父进程侧持有队列、metrics 标签、结果对象，是泄漏真正可能发生的地方。

判定不止看首尾差 —— 一次性增长（冷启动、预热）不是泄漏，**单调微涨才是**。
所以除了首尾比，还做最小二乘拟合看斜率。

用法：
- pumice-bench soak                  默认 100 次探测（快速定位是否有泄漏）
- pumice-bench soak --iterations 10000  满额长稳（NFR 原文口径，耗时数小时）
- pumice-bench soak --gate            按阈值判定，失败返回非零
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from pumice.bench.corpus import Sample, build_soak_samples

#: 默认探测次数。100 次足以让单调泄漏显形（若有 bug），
#: 且能在分钟内出结果 —— 先快速定位，再上满额长稳。
DEFAULT_ITERATIONS = 100

#: 预热次数。引擎是惰性加载的（首次用到某格式才 import 对应库），
#: 冷启动的一次性内存开销要几十次才趋于平稳，所以预热不能太少。
#: 预热结束后取第一个采样点做基线。
WARMUP_ITERATIONS = 40

#: 采样间隔：每 N 次解析记录一次。
SAMPLE_EVERY = 10

#: fd 数允许增长比例（NFR-ISO-5 的 5%）。
FD_GROWTH_LIMIT = 0.05

#: RSS 允许增长比例（NFR-ISO-5 的 5%）。
RSS_GROWTH_LIMIT = 0.05


@dataclass(frozen=True)
class ResourcePoint:
    """一次采样点。"""

    iteration: int
    fd_count: int
    rss_bytes: int

    def to_json(self) -> dict[str, Any]:
        return {
            "iteration": self.iteration,
            "fd_count": self.fd_count,
            "rss_mb": round(self.rss_bytes / 1024 / 1024, 3),
        }


@dataclass
class SoakReport:
    """长稳探测报告。"""

    iterations: int
    warmup: int
    points: list[ResourcePoint] = field(default_factory=list)
    fd_before: int = 0
    fd_after: int = 0
    rss_before: int = 0
    rss_after: int = 0
    fd_baseline: int = 0
    rss_baseline: int = 0
    fd_growth: float = 0.0
    rss_growth: float = 0.0
    fd_slope: float = 0.0
    rss_slope: float = 0.0
    duration_s: float = 0.0
    problems: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "iterations": self.iterations,
            "warmup": self.warmup,
            "fd_before": self.fd_before,
            "fd_after": self.fd_after,
            "fd_baseline": self.fd_baseline,
            "fd_growth": round(self.fd_growth, 6),
            "fd_slope": round(self.fd_slope, 8),
            "rss_before_mb": round(self.rss_before / 1024 / 1024, 3),
            "rss_after_mb": round(self.rss_after / 1024 / 1024, 3),
            "rss_baseline_mb": round(self.rss_baseline / 1024 / 1024, 3),
            "rss_growth": round(self.rss_growth, 6),
            "rss_slope": round(self.rss_slope, 8),
            "duration_s": round(self.duration_s, 3),
            "points": [p.to_json() for p in self.points],
            "problems": self.problems,
        }


def _read_resources() -> tuple[int, int]:
    """取当前进程的 fd 数与 RSS（字节）。

    psutil 是跨平台的事实标准：Linux 走 /proc，macOS 走 libproc。
    """
    import psutil

    proc = psutil.Process()
    try:
        fd_count = proc.num_fds()
    except (AttributeError, psutil.Error):
        # macOS 上 psutil 的 num_fds 可能抛 AccessDenied（系统进程限制）。
        fd_count = 0
    return fd_count, proc.memory_info().rss


def _slope(values: list[float]) -> float:
    """最小二乘斜率：每迭代的平均变化量。

    斜率显著为正说明资源随迭代单调增长 —— 这是泄漏的特征，
    而首尾差可能因为噪声看不出。
    """
    n = len(values)
    if n < 2:
        return 0.0
    mean_x = (n - 1) / 2.0
    mean_y = sum(values) / n
    num = sum((i - mean_x) * (v - mean_y) for i, v in enumerate(values))
    den = sum((i - mean_x) ** 2 for i in range(n))
    if den == 0:
        return 0.0
    return num / den


def _growth(before: int, after: int) -> float:
    if before <= 0:
        return 0.0
    return (after - before) / before


def _stable(points: list[ResourcePoint], tolerance: float = 0.01) -> bool:
    """资源是否已趋稳：最后两点的相对差不超过 tolerance。

    引擎惰性加载带来的一次性内存开销要几十次才平稳。固定预热次数不可靠
    （语料变了引擎就变了），改成「等到趋稳为止」，上限由 max_warmup 兜底。
    """
    if len(points) < 2:
        return False
    last, prev = points[-1], points[-2]
    if prev.rss_bytes <= 0:
        return False
    return abs(last.rss_bytes - prev.rss_bytes) / prev.rss_bytes <= tolerance


def run_soak(
    iterations: int = DEFAULT_ITERATIONS,
    sample_every: int = SAMPLE_EVERY,
    warmup: int = WARMUP_ITERATIONS,
    max_warmup: int = 200,
) -> SoakReport:
    """跑长稳探测：在同一进程里连续解析 N 次，采样 fd 与 RSS。"""
    from pumice.plugins.registry import load_modules
    from pumice.router import route

    load_modules()
    samples: list[Sample] = build_soak_samples()
    if not samples:
        raise RuntimeError("长稳语料为空，无法探测")

    report = SoakReport(iterations=iterations, warmup=warmup)
    started = time.perf_counter()

    fd_before, rss_before = _read_resources()
    report.fd_before = fd_before
    report.rss_before = rss_before

    warmup_points: list[ResourcePoint] = []
    actual_warmup = 0
    measuring = False
    for i in range(1, iterations + 1):
        sample = samples[i % len(samples)]
        route(sample.data, sample.format_id)

        if not measuring:
            # 预热阶段：每 sample_every 次采一点，直到资源趋稳或达到上限。
            if i % sample_every == 0:
                fd_count, rss_bytes = _read_resources()
                warmup_points.append(ResourcePoint(i, fd_count, rss_bytes))
                actual_warmup = i
                if i >= warmup and _stable(warmup_points):
                    # 资源已趋稳：转入测量阶段。
                    measuring = True
                elif i >= max_warmup:
                    # 预热到上限仍未趋稳：强行转入测量（并在报告里可见），
                    # 否则永远不会进入测量阶段。
                    measuring = True
            continue

        if (i - actual_warmup) % sample_every == 0 or i == iterations:
            fd_count, rss_bytes = _read_resources()
            report.points.append(ResourcePoint(i, fd_count, rss_bytes))

    report.warmup = actual_warmup
    fd_after, rss_after = _read_resources()
    report.fd_after = fd_after
    report.rss_after = rss_after
    report.duration_s = time.perf_counter() - started

    # 基线取「预热结束后第一个采样点」，不是迭代 0 的快照 —— 迭代 0 时引擎
    # 还没加载完，那点内存是冷启动的一次性开销（惰性 import、内存池扩张），
    # 拿它当基线会把一次性增长误判成泄漏。
    if report.points:
        baseline = report.points[0]
        report.fd_baseline = baseline.fd_count
        report.rss_baseline = baseline.rss_bytes
        report.fd_growth = _growth(baseline.fd_count, fd_after)
        report.rss_growth = _growth(baseline.rss_bytes, rss_after)
    else:
        report.fd_baseline = fd_before
        report.rss_baseline = rss_before
        report.fd_growth = _growth(fd_before, fd_after)
        report.rss_growth = _growth(rss_before, rss_after)
    report.fd_slope = _slope([float(p.fd_count) for p in report.points])
    report.rss_slope = _slope([float(p.rss_bytes) for p in report.points])
    return report


def check_gate(report: SoakReport) -> list[str]:
    """按 NFR-ISO-5 判定：fd 与 RSS 增长均不超过 5%。

    额外看斜率：若增长超过 5%，或斜率明显为正（单调增长）且总增长也超限，
    都算不通过。斜率单独超限但总量未超限时给出提示 —— 那是趋势，
    满额长稳会撞线。
    """
    problems: list[str] = []
    if report.fd_growth > FD_GROWTH_LIMIT:
        problems.append(
            f"fd 数增长 {report.fd_growth:.2%}，超过 {FD_GROWTH_LIMIT:.0%} 上限"
            f"（{report.fd_before} → {report.fd_after}）"
        )
    if report.rss_growth > RSS_GROWTH_LIMIT:
        problems.append(
            f"RSS 增长 {report.rss_growth:.2%}，超过 {RSS_GROWTH_LIMIT:.0%} 上限"
            f"（{report.rss_before / 1024 / 1024:.1f} MB → {report.rss_after / 1024 / 1024:.1f} MB）"
        )
    # 斜率为正且量级显著：即使总量尚未超限，也提示趋势（满额长稳会撞线）。
    if report.fd_slope > 0.05 and report.fd_growth > 0:
        problems.append(f"fd 数随迭代单调增长（斜率 {report.fd_slope:.3f}/次），存在泄漏趋势")
    if report.rss_slope > 1024 * 1024 and report.rss_growth > 0:
        problems.append(
            f"RSS 随迭代单调增长（斜率 {report.rss_slope / 1024 / 1024:.2f} MB/次），存在泄漏趋势"
        )
    report.problems = problems
    return problems


def format_report(report: SoakReport) -> str:
    """人读的摘要。"""
    lines = [
        f"迭代 {report.iterations} 次（预热 {report.warmup}）耗时 {report.duration_s:.1f} s",
        f"fd   基线 {report.fd_baseline} → 末点 {report.fd_after}   增长 {report.fd_growth:+.2%}   斜率 {report.fd_slope:+.3f}/次",
        f"RSS  基线 {report.rss_baseline / 1024 / 1024:.1f} → 末点 {report.rss_after / 1024 / 1024:.1f} MB"
        f"   增长 {report.rss_growth:+.2%}   斜率 {report.rss_slope / 1024 / 1024:+.3f} MB/次",
        f"冷启动快照 fd {report.fd_before} / RSS {report.rss_before / 1024 / 1024:.1f} MB（不计入基线）",
    ]
    if report.points:
        lines.append("采样点：")
        for point in report.points:
            lines.append(
                f"  iter {point.iteration:5d}   fd {point.fd_count:4d}   RSS {point.rss_bytes / 1024 / 1024:7.2f} MB"
            )
    if report.problems:
        lines.append("未过：")
        lines.extend(f"  - {p}" for p in report.problems)
    else:
        lines.append("结论：fd 与 RSS 均在 5% 上限内，且无单调增长趋势。")
    return "\n".join(lines)
