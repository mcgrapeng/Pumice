"""基准命令行入口（UG-12）。

用法：
- pumice-bench run            跑基准并打印分格式指标
- pumice-bench run --json     输出机器可读报告到 stdout
- pumice-bench run --gate     按阈值判定，失败返回非零（CI 门禁用）
- pumice-bench corpus <dir>   把语料与 gold 期望写到目录（供外部工具消费）
- pumice-bench mineru         跑 MinerU 路径基准（需要真实 MinerU 实例）
- pumice-bench perf           跑性能基准，采集 P50/P95/P99（NFR-PERF-1..6）
- pumice-bench perf --gate    按 perf-thresholds.json 判定，失败返回非零
- pumice-bench fuzz           跑畸形输入模糊测试，断言服务存活（NFR-ISO-1）
- pumice-bench soak           跑长稳探测，断言 fd 数与 RSS 增长不超过 5%（NFR-ISO-5）
- pumice-bench throughput     跑并发吞吐台架，断言 8 worker 的页吞吐（NFR-PERF-6）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pumice.bench.corpus import write_corpus, write_gold
from pumice.bench.runner import check, load_thresholds, run


def _cmd_run(args: argparse.Namespace) -> int:
    report = run()
    if args.json:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    else:
        for format_id, fmt in sorted(report.formats.items()):
            print(
                f"{format_id:6s} 样本 {fmt.samples:2d}  通过 {fmt.passed:2d}  "
                f"文本召回 {fmt.text_recall:.4f}  表格命中 {fmt.table_recall:.4f}  "
                f"平均 {fmt.avg_duration_ms:.1f} ms"
            )
        for sample in report.samples:
            if not sample.ok:
                print(f"  ✗ {sample.name}: {'; '.join(sample.failures)}")
        summary = report.decision_summary
        print(
            f"预路由决策 {summary.get('planned_pages', 0)} 页  "
            f"首候选未命中 {summary.get('first_candidate_misses', 0)} 页"
        )
        for key, count in summary.get("by_label_engine", {}).items():
            print(f"  {key}: {count}")
        print(f"总耗时 {report.total_duration_ms:.1f} ms")

    if not args.gate:
        return 0
    problems = check(report, load_thresholds(args.thresholds))
    for problem in problems:
        print(f"门槛未过：{problem}", file=sys.stderr)
    return 1 if problems else 0


def _cmd_mineru(args: argparse.Namespace) -> int:
    """MinerU 路径的基准。需要真实 MinerU 实例，没配地址就跳过。"""
    from pumice.bench.mineru_bench import run as run_mineru

    report = run_mineru()
    if report.skipped:
        print(f"跳过：{report.skipped}")
        return 0
    if args.json:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    else:
        for item in report.samples:
            mark = "✓" if item.ok else "✗"
            print(
                f"{mark} {item.name}: 召回 {item.text_recall:.4f}  "
                f"表 {item.actual_tables}/{item.expected_tables}  "
                f"{item.duration_ms:.0f} ms"
            )
            for failure in item.failures:
                print(f"    - {failure}")
        print(f"通过 {report.passed}/{len(report.samples)}  "
              f"总耗时 {report.total_duration_ms:.0f} ms")
    return 0 if report.passed == len(report.samples) else 1


def _cmd_perf(args: argparse.Namespace) -> int:
    """性能基准（NFR-PERF-1..6）。"""
    from pumice.bench.perf import check_gate, load_perf_thresholds, run_perf

    report = run_perf(repeats=args.repeats, corpus=args.corpus)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        for sample in report.samples:
            print(
                f"{sample.name:22s} {sample.format_id:6s} "
                f"冷启 {sample.cold_ms:8.0f}  P50 {sample.p50_ms:8.0f}  "
                f"P95 {sample.p95_ms:8.0f}  P99 {sample.p99_ms:8.0f} ms  "
                f"{sample.pages_per_second:8.1f} 页/s"
            )
            for failure in sample.failures:
                print(f"    - {failure}")
            for warning in sample.warnings:
                print(f"    ! {warning}")
        print(f"总耗时 {report.total_duration_s:.1f} s")

    if not args.gate:
        return 0
    passed, problems = check_gate(report, load_perf_thresholds(args.thresholds))
    for problem in problems:
        print(f"性能门槛未过：{problem}", file=sys.stderr)
    return 0 if passed else 1


def _cmd_throughput(args: argparse.Namespace) -> int:
    """并发吞吐台架（NFR-PERF-6）：8 worker 的页吞吐 ≥ 50 页/s。"""
    from pumice.bench.throughput import check_gate, format_report, run_throughput

    report = run_throughput(
        documents=args.documents,
        workers=args.workers,
        client_concurrency=args.concurrency,
        pages_per_document=args.pages,
    )
    if args.json:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    if not args.gate:
        return 0
    problems = check_gate(report)
    for problem in problems:
        print(f"吞吐门槛未过：{problem}", file=sys.stderr)
    return 1 if problems else 0


def _cmd_soak(args: argparse.Namespace) -> int:
    """长稳探测（NFR-ISO-5）：fd 数与 RSS 增长不超过 5%。"""
    from pumice.bench.soak import check_gate, format_report, run_soak

    report = run_soak(iterations=args.iterations, sample_every=args.sample_every)
    if args.json:
        print(json.dumps(report.to_json(), ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    if not args.gate:
        return 0
    problems = check_gate(report)
    for problem in problems:
        print(f"长稳门槛未过：{problem}", file=sys.stderr)
    return 1 if problems else 0


def _cmd_fuzz(args: argparse.Namespace) -> int:
    """畸形输入模糊测试（NFR-ISO-1）。"""
    from pumice.bench.fuzz import run_fuzz

    report = run_fuzz(target=args.target, isolated_sample_count=args.isolated)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(
            f"畸形输入 {report.total} 份：拒绝 {report.rejected}  "
            f"产出内容 {report.succeeded}  崩溃 {len(report.crashes)}  "
            f"意外错误码 {len(report.unexpected_codes)}"
        )
        print(f"服务存活 {report.service_alive}  后续请求正常 {report.followup_ok}")
        print(f"总耗时 {report.duration_s:.1f} s")
        for crash in report.crashes[:10]:
            print(f"  崩溃：{crash}", file=sys.stderr)
        for code in report.unexpected_codes[:10]:
            print(f"  意外错误码：{code}", file=sys.stderr)
    healthy = (
        report.service_alive
        and report.followup_ok
        and not report.crashes
        and not report.unexpected_codes
    )
    return 0 if healthy else 1


def _cmd_report(args: argparse.Namespace) -> int:
    """一键体检：跑一遍全部台架，出可交付的结论。"""
    from pumice.bench.report import build_report, write_report

    report = build_report()
    if args.output:
        path = write_report(report, args.output)
        print(f"报告已写入 {path}")
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(report.to_markdown())
    if args.gate and not report.passed:
        return 1
    return 0


def _cmd_corpus(args: argparse.Namespace) -> int:
    directory = Path(args.directory)
    written = write_corpus(directory)
    gold = write_gold(directory)
    print(f"语料 {len(written)} 份 → {directory}")
    print(f"gold 期望 → {gold}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pumice-bench", description="Pumice 基准设施")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="跑基准")
    run_parser.add_argument("--json", action="store_true", help="输出机器可读报告")
    run_parser.add_argument("--gate", action="store_true", help="按阈值判定，失败返回非零")
    run_parser.add_argument("--thresholds", default="", help="阈值文件路径")
    run_parser.set_defaults(func=_cmd_run)

    corpus_parser = sub.add_parser("corpus", help="导出语料与 gold 期望")
    corpus_parser.add_argument("directory", help="输出目录")
    corpus_parser.set_defaults(func=_cmd_corpus)

    mineru_parser = sub.add_parser("mineru", help="跑 MinerU 路径基准（需真实实例）")
    mineru_parser.add_argument("--json", action="store_true", help="输出机器可读报告")
    mineru_parser.set_defaults(func=_cmd_mineru)

    perf_parser = sub.add_parser("perf", help="跑性能基准（NFR-PERF-1..6）")
    perf_parser.add_argument("--json", action="store_true", help="输出机器可读报告")
    perf_parser.add_argument("--gate", action="store_true", help="按阈值判定，失败返回非零")
    perf_parser.add_argument("--thresholds", default="", help="阈值文件路径")
    perf_parser.add_argument(
        "--repeats", type=int, default=5, help="每份样本跑几轮（P95 至少要 5 轮）"
    )
    perf_parser.add_argument(
        "--corpus",
        default="perf",
        choices=("perf", "quality"),
        help="perf 用 NFR 规模语料，quality 用能力边界语料",
    )
    perf_parser.set_defaults(func=_cmd_perf)

    throughput_parser = sub.add_parser(
        "throughput", help="并发吞吐台架：8 worker 的页吞吐（NFR-PERF-6）"
    )
    throughput_parser.add_argument("--json", action="store_true", help="输出机器可读报告")
    throughput_parser.add_argument(
        "--workers", type=int, default=8, help="服务端 worker 并发度（NFR 口径是 8）"
    )
    throughput_parser.add_argument(
        "--concurrency", type=int, default=16, help="客户端并发请求数"
    )
    throughput_parser.add_argument("--documents", type=int, default=40, help="总文档份数")
    throughput_parser.add_argument(
        "--pages", type=int, default=10, help="每份文档页数（NFR 口径是 10 页）"
    )
    throughput_parser.add_argument("--gate", action="store_true", help="按阈值判定，失败返回非零")
    throughput_parser.set_defaults(func=_cmd_throughput)

    soak_parser = sub.add_parser("soak", help="长稳探测：fd 数与 RSS 增长不超过 5%（NFR-ISO-5）")
    soak_parser.add_argument("--json", action="store_true", help="输出机器可读报告")
    soak_parser.add_argument(
        "--iterations", type=int, default=100, help="迭代次数（NFR 满额口径为 10000）"
    )
    soak_parser.add_argument("--sample-every", type=int, default=10, help="每几次采样一次")
    soak_parser.add_argument("--gate", action="store_true", help="按阈值判定，失败返回非零")
    soak_parser.set_defaults(func=_cmd_soak)

    fuzz_parser = sub.add_parser("fuzz", help="跑畸形输入模糊测试（NFR-ISO-1）")
    fuzz_parser.add_argument("--json", action="store_true", help="输出机器可读报告")
    fuzz_parser.add_argument("--target", type=int, default=1000, help="畸形文件数量")
    fuzz_parser.add_argument(
        "--isolated", type=int, default=15, help="隔离层抽多少份（覆盖 15 条种子）"
    )
    fuzz_parser.set_defaults(func=_cmd_fuzz)

    report_parser = sub.add_parser(
        "report", help="一键体检：跑一遍全部台架，出可交付的结论"
    )
    report_parser.add_argument("--json", action="store_true", help="输出机器可读报告")
    report_parser.add_argument(
        "--output", default="", help="把 Markdown 报告写到该路径"
    )
    report_parser.add_argument(
        "--gate", action="store_true", help="有未达标项时返回非零"
    )
    report_parser.set_defaults(func=_cmd_report)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
