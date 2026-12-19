"""基准命令行入口（UG-12）。

用法：
- pumice-bench run            跑基准并打印分格式指标
- pumice-bench run --json     输出机器可读报告到 stdout
- pumice-bench run --gate     按阈值判定，失败返回非零（CI 门禁用）
- pumice-bench corpus <dir>   把语料与 gold 期望写到目录（供外部工具消费）
- pumice-bench mineru         跑 MinerU 路径基准（需要真实 MinerU 实例）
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

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
