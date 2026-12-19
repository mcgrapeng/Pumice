"""基准命令行入口（UG-12）。

用法：
- pumice-bench run            跑基准并打印分格式指标
- pumice-bench run --json     输出机器可读报告到 stdout
- pumice-bench run --gate     按阈值判定，失败返回非零（CI 门禁用）
- pumice-bench corpus <dir>   把语料与 gold 期望写到目录（供外部工具消费）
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

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
