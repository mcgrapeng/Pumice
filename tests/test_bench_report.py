"""一键体检报告的测试。

报告是给客户看的，所以它必须诚实：
- 没跑的项标「未执行」，不能悄悄跳过；
- 判定必须用台架自己的常量与阈值，不能硬编码；
- Markdown 要能直接交付 —— 含结论、含环境事实、含未执行清单。
"""

from __future__ import annotations

from pathlib import Path

from pumice.bench import report as report_module
from pumice.bench.report import Advisory, Check, Report, build_report, write_report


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


def test_advisory_states_missing_impact_and_remedy() -> None:
    advisory = Advisory(missing="pdftoppm", impact="扫描件 OCR 未验证", remedy="用 render 镜像")
    data = advisory.to_dict()
    assert data["missing"] == "pdftoppm"
    assert data["impact"] == "扫描件 OCR 未验证"
    assert data["remedy"] == "用 render 镜像"


def test_markdown_includes_advisories_with_remedy() -> None:
    report = Report(
        generated_at="2026-12-21T00:00:00+08:00",
        environment={"平台": "Linux"},
        checks=[Check(name="延迟 perf_scan_10p", target="P95", measured="—", passed=False)],
        advices=[
            Advisory(
                missing="pdftoppm（poppler-utils）",
                impact="扫描版 PDF 无法栅格化",
                remedy="改用例外组件镜像 --target render",
            )
        ],
    )
    text = report.to_markdown()
    assert "## 处置建议" in text
    assert "缺 pdftoppm（poppler-utils）" in text
    assert "扫描版 PDF 无法栅格化" in text
    assert "--target render" in text



def test_missing_mineru_is_reported_as_an_advisory() -> None:
    report = Report(
        generated_at="2026-12-21T00:00:00+08:00",
        environment={"MinerU": "未配置（PDF 走本地引擎）"},
        checks=[],
    )
    report_module._advices(report)
    assert any("PUMICE_MINERU_URL" in item.missing for item in report.advices)


def _fake_missing(binary: str, display: str, plugins: list[str], formats: list[str]):
    from pumice.bench.requirements import MissingRequirement

    return MissingRequirement(
        binary=binary,
        display=display,
        remedy="用例外组件镜像 --target render",
        plugins=plugins,
        formats=formats,
    )


def test_advisory_impact_comes_from_plugin_declarations(monkeypatch) -> None:
    """影响面来自插件声明，不来自手写映射。"""
    monkeypatch.setattr(
        report_module.requirements,
        "missing_requirements",
        lambda: [
            _fake_missing("pdftoppm", "pdftoppm（poppler-utils）", ["tesseract-pdf"], ["pdf"])
        ],
    )
    report = Report(generated_at="2026-12-21T00:00:00+08:00", environment={}, checks=[])
    report_module._advices(report)
    assert len(report.advices) == 1
    advice = report.advices[0]
    assert advice.missing == "pdftoppm（poppler-utils）"
    assert "tesseract-pdf" in advice.impact
    assert "pdf" in advice.impact


def test_advisory_names_the_failing_plugin_when_its_note_says_so(monkeypatch) -> None:
    monkeypatch.setattr(
        report_module.requirements,
        "missing_requirements",
        lambda: [_fake_missing("soffice", "soffice（LibreOffice）", ["soffice-pdf"], ["docx"])],
    )
    report = Report(
        generated_at="2026-12-21T00:00:00+08:00",
        environment={},
        checks=[
            Check(
                name="延迟 perf_docx_50p",
                target="P95 < 2000ms",
                measured="P95 3000ms",
                passed=False,
                note="soffice-pdf 渲染定位未生效",
            )
        ],
    )
    report_module._advices(report)
    advice = report.advices[0]
    assert "perf_docx_50p" in advice.impact


def test_advisory_does_not_blame_a_missing_binary_for_unrelated_failures(monkeypatch) -> None:
    """归因纪律：XLSX 因数据截断未达标，与缺 soffice 无关。"""
    monkeypatch.setattr(
        report_module.requirements,
        "missing_requirements",
        lambda: [_fake_missing("soffice", "soffice（LibreOffice）", ["soffice-pdf"], ["docx"])],
    )
    report = Report(
        generated_at="2026-12-21T00:00:00+08:00",
        environment={},
        checks=[
            Check(
                name="延迟 perf_xlsx_100kx20",
                target="P95 < 30000ms",
                measured="P95 2590ms",
                passed=False,
                note="解析告警 xlsx_table_truncated_shape",
            )
        ],
    )
    report_module._advices(report)
    advice = report.advices[0]
    assert "perf_xlsx_100kx20" not in advice.impact


def test_no_advisory_when_all_external_requirements_are_present(monkeypatch) -> None:
    monkeypatch.setattr(report_module.requirements, "missing_requirements", list)
    report = Report(generated_at="2026-12-21T00:00:00+08:00", environment={}, checks=[])
    report_module._advices(report)
    assert report.advices == []
