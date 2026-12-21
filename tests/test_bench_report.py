"""一键体检报告的测试。

报告是给客户看的，所以它必须诚实：
- 没跑的项标「未执行」，不能悄悄跳过；
- 判定必须用台架自己的常量与阈值，不能硬编码；
- Markdown 要能直接交付 —— 含结论、含环境事实、含未执行清单。
"""

from __future__ import annotations

from pathlib import Path

from pumice.bench.report import Check, Report, build_report, write_report


def test_check_records_measured_and_target() -> None:
    check = Check(name="延迟", target="P95 < 3000ms", measured="P95 120ms", passed=True)
    data = check.to_dict()
    assert data["name"] == "延迟"
    assert data["target"] == "P95 < 3000ms"
    assert data["measured"] == "P95 120ms"
    assert data["passed"] is True


def test_report_passes_only_when_nothing_failed() -> None:
    report = Report(checks=[Check("a", "t", "m", True), Check("b", "t", "m", None)])
    assert report.passed is True

    report.checks.append(Check("c", "t", "m", False))
    assert report.passed is False


def test_markdown_states_verdict_and_environment() -> None:
    report = Report(
        generated_at="2026-12-21T10:00:00+08:00",
        environment={"平台": "Darwin arm64", "OCR 引擎 tesseract": "/usr/bin/tesseract"},
        checks=[Check("延迟 perf_pdf_10p", "P95 < 3000ms", "P95 120ms", True)],
    )
    text = report.to_markdown()
    assert "# Pumice 部署体检报告" in text
    assert "全部检查项通过" in text
    assert "Darwin arm64" in text
    assert "P95 < 3000ms" in text
    assert "P95 120ms" in text


def test_markdown_lists_failed_checks() -> None:
    report = Report(
        checks=[
            Check("长稳：常驻内存", "增长 ≤ 5%", "增长 12.00%", False),
        ]
    )
    text = report.to_markdown()
    assert "未达标" in text
    assert "长稳：常驻内存" in text


def test_markdown_marks_unexecuted_items() -> None:
    report = Report(
        checks=[Check("扫描件 OCR", "P95 < 20000ms", "未执行", None)],
        skipped=["扫描件 OCR：环境里没有 pdftoppm"],
    )
    text = report.to_markdown()
    assert "未执行" in text
    assert "未执行" in text
    assert "环境里没有 pdftoppm" in text
    # 「未执行」不等于「已验证通过」
    assert report.passed is True


def test_write_report_creates_file() -> None:
    report = Report(checks=[Check("a", "t", "m", True)])
    target = Path("/tmp/pumice-test-report/report.md")
    written = write_report(report, target)
    assert written.is_file()
    content = written.read_text(encoding="utf-8")
    assert "# Pumice 部署体检报告" in content


def test_build_report_collects_environment_facts(monkeypatch) -> None:
    """环境事实要含平台与 OCR 栈 —— 客户要据此判断结果是否适用于自己。"""
    import pumice.bench.report as report_module

    monkeypatch.setattr(report_module, "_run_perf", lambda report: None)
    monkeypatch.setattr(report_module, "_run_throughput", lambda report: None)
    monkeypatch.setattr(report_module, "_run_soak", lambda report: None)
    monkeypatch.setattr(report_module, "_run_fuzz", lambda report: None)

    report = build_report()
    assert "平台" in report.environment
    assert "Python" in report.environment
    assert "OCR 引擎 tesseract" in report.environment
    assert report.generated_at
