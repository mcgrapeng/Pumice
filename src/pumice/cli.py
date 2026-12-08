"""命令行客户端（NFR-API-4）。

客户内网批处理与排障用的薄壳：所有 HTTP 语义都在 SDK 里，这里只做参数解析、
输出与退出码。输出是 JSON，脚本可以直接管道处理。

退出码：
- 0 成功
- 1 任务失败（解析错误码在 stdout 的 JSON 里）
- 2 用法或参数错误
- 3 服务端拒绝（认证、配额、队列满、格式不支持等）
- 4 轮询超时

认证从环境变量读，不进命令行历史：`PUMICE_API_KEY` 或 `PUMICE_TOKEN`。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from pumice.client import Job, JobFailed, Pumice, PumiceError

EXIT_OK = 0
EXIT_JOB_FAILED = 1
EXIT_USAGE = 2
EXIT_REJECTED = 3
EXIT_TIMEOUT = 4


class UsageError(Exception):
    """参数或环境不齐。退出码 2，与 argparse 自己的用法错误一致。"""


def _emit(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _job_payload(job: Job) -> dict[str, Any]:
    return {
        "jobId": job.job_id,
        "status": job.status,
        "requestId": job.request_id,
        "createdAt": job.created_at,
        "finishedAt": job.finished_at,
        "result": job.result,
        "warnings": list(job.warnings),
    }


def _client(args: argparse.Namespace) -> Pumice:
    api_key = os.environ.get("PUMICE_API_KEY")
    token = os.environ.get("PUMICE_TOKEN")
    if not api_key and not token:
        raise UsageError("缺少凭证：设置 PUMICE_API_KEY 或 PUMICE_TOKEN")
    return Pumice(args.url, api_key=api_key, token=token, timeout=args.http_timeout)


def _run(args: argparse.Namespace, action) -> int:
    try:
        with _client(args) as client:
            return action(client, args)
    except UsageError as exc:
        _emit({"error": {"code": "usage", "message": str(exc)}})
        return EXIT_USAGE
    except JobFailed as exc:
        _emit({"error": {"code": exc.code, "message": exc.message, "requestId": exc.request_id}})
        return EXIT_JOB_FAILED
    except PumiceError as exc:
        _emit(
            {
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "requestId": exc.request_id,
                    "status": exc.status_code,
                }
            }
        )
        return EXIT_REJECTED
    except TimeoutError as exc:
        _emit({"error": {"code": "client_timeout", "message": str(exc)}})
        return EXIT_TIMEOUT


def _cmd_parse(client: Pumice, args: argparse.Namespace) -> int:
    job = client.parse(
        args.path, plugin=args.plugin, idempotency_key=args.idempotency_key, wait_s=args.wait
    )
    if args.output:
        Path(args.output).write_text(
            json.dumps(job.result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        _emit({"jobId": job.job_id, "status": job.status, "written": args.output})
    else:
        _emit(_job_payload(job))
    return EXIT_OK


def _cmd_submit(client: Pumice, args: argparse.Namespace) -> int:
    job = client.submit(args.path, plugin=args.plugin, idempotency_key=args.idempotency_key)
    _emit(_job_payload(job))
    return EXIT_OK


def _cmd_get(client: Pumice, args: argparse.Namespace) -> int:
    _emit(_job_payload(client.get(args.job_id)))
    return EXIT_OK


def _cmd_result(client: Pumice, args: argparse.Namespace) -> int:
    _emit(_job_payload(client.result(args.job_id)))
    return EXIT_OK


def _cmd_wait(client: Pumice, args: argparse.Namespace) -> int:
    job = client.wait(args.job_id, timeout_s=args.wait, poll_interval_s=args.poll)
    _emit(_job_payload(job))
    return EXIT_OK


def _cmd_cancel(client: Pumice, args: argparse.Namespace) -> int:
    _emit(_job_payload(client.cancel(args.job_id)))
    return EXIT_OK


def _cmd_jobs(client: Pumice, args: argparse.Namespace) -> int:
    _emit(client.jobs(cursor=args.cursor, limit=args.limit))
    return EXIT_OK


def _cmd_health(client: Pumice, *_args: Any) -> int:
    _emit(client.health())
    return EXIT_OK


def _cmd_version(client: Pumice, *_args: Any) -> int:
    _emit(client.version())
    return EXIT_OK


def _cmd_batch(client: Pumice, args: argparse.Namespace) -> int:
    """逐个提交并等终态。失败的继续跑，最后汇总——批处理不该因一个坏文件全停。"""
    paths = sorted(
        path for pattern in args.patterns for path in Path().glob(pattern) if path.is_file()
    )
    if not paths:
        raise UsageError("没有匹配到任何文件")

    outcomes: list[dict[str, Any]] = []
    failed = 0
    for path in paths:
        try:
            job = client.parse(path, plugin=args.plugin, wait_s=args.wait)
            outcomes.append(
                {
                    "path": str(path),
                    "jobId": job.job_id,
                    "status": job.status,
                    "result": job.result,
                }
            )
        except JobFailed as exc:
            failed += 1
            outcomes.append(
                {"path": str(path), "status": "failed", "code": exc.code, "message": exc.message}
            )
    if args.output_dir:
        out = Path(args.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        for item in outcomes:
            if item.get("result") is not None:
                (out / f"{Path(item['path']).stem}.json").write_text(
                    json.dumps(item["result"], ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
    _emit({"total": len(outcomes), "failed": failed, "items": outcomes})
    return EXIT_JOB_FAILED if failed else EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pumice-client",
        description="Pumice 命令行客户端。凭证从 PUMICE_API_KEY 或 PUMICE_TOKEN 读。",
    )
    parser.add_argument("--url", default=os.environ.get("PUMICE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--http-timeout", type=float, default=120.0)
    commands = parser.add_subparsers(dest="command", required=True)

    def add_submit_args(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("path")
        sub.add_argument("--plugin")
        sub.add_argument("--idempotency-key")

    parse = commands.add_parser("parse", help="提交并等到终态")
    add_submit_args(parse)
    parse.add_argument("--wait", type=float, help="轮询上限秒数；缺省一直等")
    parse.add_argument("--output", help="把结果写进文件，只在 stdout 报任务摘要")
    parse.set_defaults(action=_cmd_parse)

    submit = commands.add_parser("submit", help="异步提交，立即返回")
    add_submit_args(submit)
    submit.set_defaults(action=_cmd_submit)

    for name, handler, help_text in (
        ("get", _cmd_get, "查任务状态"),
        ("result", _cmd_result, "取回结果"),
        ("cancel", _cmd_cancel, "取消任务"),
    ):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("job_id")
        sub.set_defaults(action=handler)

    wait = commands.add_parser("wait", help="轮询到终态")
    wait.add_argument("job_id")
    wait.add_argument("--wait", type=float)
    wait.add_argument("--poll", type=float, default=1.0)
    wait.set_defaults(action=_cmd_wait)

    jobs = commands.add_parser("jobs", help="列出本租户任务")
    jobs.add_argument("--cursor")
    jobs.add_argument("--limit", type=int, default=20)
    jobs.set_defaults(action=_cmd_jobs)

    commands.add_parser("health", help="健康自省").set_defaults(action=_cmd_health)
    commands.add_parser("version", help="版本自省").set_defaults(action=_cmd_version)

    batch = commands.add_parser("batch", help="批量解析，逐个提交")
    batch.add_argument("patterns", nargs="+", help="glob，如 'docs/*.pdf'")
    batch.add_argument("--plugin")
    batch.add_argument("--wait", type=float)
    batch.add_argument("--output-dir", help="每个结果写一个同名 json")
    batch.set_defaults(action=_cmd_batch)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return _run(args, args.action)


if __name__ == "__main__":
    raise SystemExit(main())
