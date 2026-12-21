"""一键体检报告：跑一遍台架，出一份可交付的结论（UG-22）。

为什么单独做：台架各自输出的是数字，客户要的是「这台机器行不行」。
报告把性能、吞吐、长稳、畸形输入四类台架串起来，每项对上 NFR 的
目标值给出通过 / 不通过，最后附环境事实 —— 客户看到的是一份结论，
不是一堆需要自己解读的日志。

**口径纪律**：只报实测到的数字。没跑的项标「未执行」，不拿别的台架的
数字顶替，也不因为环境缺依赖就把该项悄悄跳过 —— 跳过必须显式，
因为「没测」和「测过没问题」是两回事。
"""

from __future__ import annotations

import platform
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pumice.bench import fuzz, perf, soak, throughput

# 台架里会拉起子进程，报告模式给更宽的预算（客户机器可能更慢）
PERF_REPEATS = 5
THROUGHPUT_DOCUMENTS = 40
THROUGHPUT_CONCURRENCY = 16
THROUGHPUT_WORKERS = 8
SOAK_ITERATIONS = 200
FUZZ_TARGET = 300


@dataclass
class Check:
    """一项检查的结果。"""

    name: str
    target: str
    measured: str
    passed: bool | None  # None = 未执行
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "target": self.target,
            "measured": self.measured,
            "passed": self.passed,
            "note": self.note,
        }


@dataclass
class Advisory:
    """一条处置建议：缺了什么、影响什么、怎么补。

    为什么要单独一段：客户看到「未执行」时不知道该做什么。缺依赖
    不是客户的错（默认镜像按 ADR-009 就不装例外组件），但必须说清
    后果与补救路径，否则报告只是罗列现象。
    """

    missing: str
    impact: str
    remedy: str

    def to_dict(self) -> dict[str, Any]:
        return {"missing": self.missing, "impact": self.impact, "remedy": self.remedy}


@dataclass
class Report:
    """一次体检的完整结论。"""

    generated_at: str = ""
    environment: dict[str, Any] = field(default_factory=dict)
    checks: list[Check] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    advices: list[Advisory] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(check.passed is not False for check in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "environment": self.environment,
            "passed": self.passed,
            "checks": [check.to_dict() for check in self.checks],
            "skipped": list(self.skipped),
            "advices": [advisory.to_dict() for advisory in self.advices],
        }

    def to_markdown(self) -> str:
        """出 Markdown —— 这份报告要能直接发给客户。"""
        lines: list[str] = []
        lines.append("# Pumice 部署体检报告")
        lines.append("")
        lines.append(f"生成时间：{self.generated_at}")
        lines.append("")
        lines.append("## 结论")
        lines.append("")
        if self.passed:
            lines.append("**全部检查项通过。**")
        else:
            failed = [check for check in self.checks if check.passed is False]
            names = "、".join(check.name for check in failed)
            lines.append(f"**{len(failed)} 项未达标：{names}。**")
        lines.append("")
        lines.append("## 环境事实")
        lines.append("")
        for key, value in self.environment.items():
            lines.append(f"- **{key}**：{value}")
        lines.append("")
        lines.append("## 检查项")
        lines.append("")
        lines.append("| 检查项 | 目标 | 实测 | 结论 |")
        lines.append("|---|---|---|---|")
        for check in self.checks:
            verdict = {True: "通过", False: "未达标", None: "未执行"}[check.passed]
            lines.append(
                f"| {check.name} | {check.target} | {check.measured} | {verdict} |"
            )
        lines.append("")
        notes = [check for check in self.checks if check.note]
        if notes:
            lines.append("## 备注")
            lines.append("")
            for check in notes:
                lines.append(f"- **{check.name}**：{check.note}")
            lines.append("")
        if self.advices:
            lines.append("## 处置建议")
            lines.append("")
            lines.append(
                "以下依赖缺失会让相关检查项无法验证。"
                "按 ADR-009，默认镜像不含例外组件，"
                "需要这些能力时用 `--target render` 镜像。"
            )
            lines.append("")
            for advisory in self.advices:
                lines.append(f"### 缺 {advisory.missing}")
                lines.append("")
                lines.append(f"- **影响**：{advisory.impact}")
                lines.append(f"- **处理**：{advisory.remedy}")
                lines.append("")
        if self.skipped:
            lines.append("## 未执行")
            lines.append("")
            lines.append(
                "以下台架未执行 —— 「未执行」不等于「已验证通过」，"
                "环境具备条件后请补跑："
            )
            lines.append("")
            for item in self.skipped:
                lines.append(f"- {item}")
            lines.append("")
        lines.append("---")
        lines.append("")
        lines.append(
            "本报告的每个数字都由 Pumice 自带的台架现场测得，"
            "不引用任何历史值或外部基准。"
        )
        return "\n".join(lines)


def _environment() -> dict[str, Any]:
    """采集环境事实 —— 客户判断「结果是否适用于我」需要这些。"""
    facts: dict[str, Any] = {
        "平台": f"{platform.system()} {platform.release()} / {platform.machine()}",
        "Python": platform.python_version(),
    }
    for binary, label in (
        ("tesseract", "OCR 引擎 tesseract"),
        ("pdftoppm", "PDF 栅格化 pdftoppm"),
        ("soffice", "Office 渲染 soffice"),
    ):
        path = shutil.which(binary)
        facts[label] = path or "未安装"
    facts["MinerU"] = "已配置" if _mineru_configured() else "未配置（PDF 走本地引擎）"
    return facts


def _mineru_configured() -> bool:
    import os

    return bool(os.environ.get("PUMICE_MINERU_URL"))


def _advices(report: Report) -> None:
    """按缺了什么给处置建议 —— 光说「未执行」客户不知道该做什么。

    归因纪律：建议只陈述「哪些能力因此无法验证」，不把无关的失败算到
    缺失依赖头上。比如 XLSX 因数据截断而未达标，与缺 soffice 无关，
    不能写成「缺 soffice 导致 XLSX 未达标」—— 那是误导客户去查错方向。
    """
    env = report.environment
    failed = [check for check in report.checks if check.passed is not True]

    def _failed_mentioning(keywords: tuple[str, ...]) -> list[str]:
        """只挑失败原因里明确提到这些词的检查项。"""
        return [
            check.name
            for check in failed
            if any(keyword in check.note for keyword in keywords)
        ]

    scan_failed = "延迟 perf_scan_10p" in {check.name for check in failed}

    if env.get("PDF 栅格化 pdftoppm") == "未安装":
        if scan_failed:
            report.advices.append(
                Advisory(
                    missing="pdftoppm（poppler-utils）",
                    impact="扫描版 PDF 无法栅格化，扫描件 OCR 延迟未验证",
                    remedy=(
                        "改用例外组件镜像："
                        "`docker build --target render -t pumice:render .`"
                        "（构建前先跑 "
                        "`scripts/fetch-artifacts.sh linux/amd64 exception` 拉取产物）。"
                        "该镜像含 poppler 与 LibreOffice，"
                        "装好后重跑 `pumice-bench report` 即可补上这一项。"
                    ),
                )
            )
        else:
            report.advices.append(
                Advisory(
                    missing="pdftoppm（poppler-utils）",
                    impact="扫描版 PDF 的栅格化路径未验证（本次该项未产出失败记录）",
                    remedy=(
                        "需要验证扫描件 OCR 时改用 `--target render` 镜像"
                        "（含 poppler）；默认镜像按 ADR-009 不含例外组件。"
                    ),
                )
            )
    if env.get("OCR 引擎 tesseract") == "未安装":
        report.advices.append(
            Advisory(
                missing="tesseract（含 chi_sim 语言包）",
                impact="扫描件与图片 OCR 不可用，OCR 相关延迟未验证",
                remedy=(
                    "默认镜像已含 tesseract；若客户自行精简过镜像，"
                    "请装回 `tesseract-ocr` 与 `tesseract-ocr-chi-sim`。"
                ),
            )
        )
    if env.get("Office 渲染 soffice") == "未安装":
        render_failed = _failed_mentioning(("soffice", "渲染"))
        impact = "Office 渲染定位与格式回退路径未验证"
        if render_failed:
            impact += f"；直接影响：{'、'.join(render_failed)}"
        report.advices.append(
            Advisory(
                missing="soffice（LibreOffice）",
                impact=impact,
                remedy=(
                    "用 `--target render` 镜像（含 LibreOffice）；"
                    "它同时提供 `soffice-pdf` 与 `pdftotext` 转换器。"
                ),
            )
        )
    if env.get("MinerU", "").startswith("未配置"):
        report.advices.append(
            Advisory(
                missing="PUMICE_MINERU_URL（MinerU 服务地址）",
                impact="PDF 走本地引擎：版面分析与表格结构保真度低于 MinerU",
                remedy=(
                    "若客户环境部署了 MinerU，设置 `PUMICE_MINERU_URL` 后重启服务，"
                    "PDF 会优先走 MinerU；未配置时的实测数字只代表本地引擎路径。"
                ),
            )
        )


def _run_perf(report: Report) -> None:
    """单份延迟分布（NFR-PERF-1..5）。"""
    thresholds = perf.load_perf_thresholds()
    if not thresholds:
        report.skipped.append("性能延迟（P95/P99）：没有阈值文件，未判门禁")
        return
    try:
        result = perf.run_perf(repeats=PERF_REPEATS, corpus="perf")
    except Exception as exc:  # noqa: BLE001 - 报告要继续跑完其余项
        report.skipped.append(f"性能延迟：台架执行失败（{exc}）")
        return
    passed, problems = perf.check_gate(result, thresholds)
    for metric in result.samples:
        rule = thresholds.get("samples", {}).get(metric.name, {})
        item_passed: bool | None = None
        item_problems: list[str] = []
        p95_limit = rule.get("p95_ms")
        if p95_limit is not None:
            if metric.p95_ms > p95_limit:
                item_problems.append(f"P95 {metric.p95_ms:.0f}ms > {p95_limit}ms")
            else:
                item_passed = True
        p99_limit = rule.get("p99_ms")
        if p99_limit is not None:
            if metric.p99_ms > p99_limit:
                item_problems.append(f"P99 {metric.p99_ms:.0f}ms > {p99_limit}ms")
            else:
                item_passed = True if item_passed is None else item_passed
        blocked = rule.get("fail_on_warnings") or []
        hits = [w for w in metric.warnings if any(key in w for key in blocked)]
        if hits:
            item_problems.append(f"解析告警 {'; '.join(hits)}")
            item_passed = False
        if metric.failures:
            item_problems.extend(metric.failures)
            item_passed = False
        if item_passed is None and not item_problems:
            item_passed = None  # 阈值里没有这一项的门槛
        notes = [f"冷启 {metric.cold_ms:.0f}ms"]
        if metric.warnings:
            notes.append(f"告警 {metric.warnings}")
        report.checks.append(
            Check(
                name=f"延迟 {metric.name}",
                target=_perf_target(metric.name, thresholds),
                measured=(
                    f"P50 {metric.p50_ms:.0f}ms / P95 {metric.p95_ms:.0f}ms / "
                    f"P99 {metric.p99_ms:.0f}ms"
                ),
                passed=item_passed,
                note="；".join(item_problems + notes),
            )
        )
    report.checks.append(
        Check(
            name="延迟门禁汇总",
            target="全部样本达标",
            measured="全部达标" if passed else f"{len(problems)} 项未达标",
            passed=passed,
            note="；".join(problems),
        )
    )


def _perf_target(name: str, thresholds: dict[str, Any]) -> str:
    rule = thresholds.get("samples", {}).get(name, {})
    parts = []
    if rule.get("p95_ms") is not None:
        parts.append(f"P95 < {rule['p95_ms']}ms")
    if rule.get("p99_ms") is not None:
        parts.append(f"P99 < {rule['p99_ms']}ms")
    return "、".join(parts) or "无门槛"


def _run_throughput(report: Report) -> None:
    """并发吞吐（NFR-PERF-6）。"""
    floor = throughput.THROUGHPUT_FLOOR_PAGES_PER_S
    try:
        result = throughput.run_throughput(
            workers=THROUGHPUT_WORKERS,
            client_concurrency=THROUGHPUT_CONCURRENCY,
            documents=THROUGHPUT_DOCUMENTS,
            pages_per_document=10,
        )
    except Exception as exc:  # noqa: BLE001
        report.skipped.append(f"并发吞吐：台架执行失败（{exc}）")
        return
    problems = throughput.check_gate(result)
    report.checks.append(
        Check(
            name=f"并发吞吐（{THROUGHPUT_WORKERS} worker）",
            target=f"≥ {floor:.0f} 页/s，0 份失败",
            measured=f"{result.pages_per_s:.1f} 页/s"
            f"（{result.total_pages} 页 / {result.wall_s:.2f}s，失败 {result.failed} 份）",
            passed=not problems,
            note="；".join(problems),
        )
    )


def _run_soak(report: Report) -> None:
    """长稳：fd 与 RSS 是否增长（NFR-ISO-5）。"""
    try:
        result = soak.run_soak(iterations=SOAK_ITERATIONS)
    except Exception as exc:  # noqa: BLE001
        report.skipped.append(f"长稳探测：台架执行失败（{exc}）")
        return
    report.checks.append(
        Check(
            name="长稳：文件描述符",
            target=f"增长 ≤ {soak.FD_GROWTH_LIMIT:.0%}",
            measured=f"{result.fd_baseline} → {result.fd_after}"
            f"（{result.fd_growth:+.2%}）",
            passed=result.fd_growth <= soak.FD_GROWTH_LIMIT,
            note="基线取预热结束后的采样点，不含引擎冷启动的一次性开销",
        )
    )
    report.checks.append(
        Check(
            name="长稳：常驻内存",
            target=f"增长 ≤ {soak.RSS_GROWTH_LIMIT:.0%}",
            measured=(
                f"{result.rss_baseline / 1024 / 1024:.1f}MB → "
                f"{result.rss_after / 1024 / 1024:.1f}MB"
                f"（{result.rss_growth:+.2%}）"
            ),
            passed=result.rss_growth <= soak.RSS_GROWTH_LIMIT,
            note=f"{result.iterations} 次解析后；预热 {result.warmup} 次",
        )
    )


def _run_fuzz(report: Report) -> None:
    """畸形输入（NFR-ISO-1）。"""
    try:
        result = fuzz.run_fuzz(target=FUZZ_TARGET)
    except Exception as exc:  # noqa: BLE001
        report.skipped.append(f"畸形输入：台架执行失败（{exc}）")
        return
    report.checks.append(
        Check(
            name="畸形输入不崩溃",
            target=f"{FUZZ_TARGET} 份畸形文档，0 崩溃",
            measured=f"{result.total} 份，崩溃 {len(result.crashes)} 份，"
            f"意外错误码 {len(result.unexpected_codes)} 个",
            passed=not result.crashes and result.service_alive,
            note=(
                ""
                if result.service_alive
                else "服务在畸形输入后不再存活"
            ),
        )
    )


def build_report() -> Report:
    """跑一遍全部台架，出一份体检报告。"""
    report = Report(
        generated_at=datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        environment=_environment(),
    )
    _run_perf(report)
    _run_throughput(report)
    _run_soak(report)
    _run_fuzz(report)
    _advices(report)
    return report


def write_report(report: Report, output: Path | str) -> Path:
    """把报告写成 Markdown 文件。"""
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report.to_markdown(), encoding="utf-8")
    return target
