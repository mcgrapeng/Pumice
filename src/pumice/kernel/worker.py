"""内核工作进程：读一行请求 → 跑插件 → 写一行响应（ADR-001 / ADR-004）。

进程在启动时把 fd 1 重定向到 fd 2，插件往 stdout 打印的任何东西都并入结构化
日志通道，不会污染协议行。协议行走启动时另存的那一份 fd 1。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import TextIO

from pumice.errors import ParseError, public_message
from pumice.kernel.limits import apply_cpu_limit
from pumice.kernel.protocol import ParseRequest, ParseResponse
from pumice.plugins.registry import load_modules
from pumice.quality import classify_error
from pumice.router import route


def _log(event: str, **fields: object) -> None:
    sys.stderr.write(json.dumps({"event": event, **fields}, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def _write_result_file(payload: str) -> str:
    # 结果文件写在当前工作目录（= 父进程建的任务目录，NFR-ISO-4），
    # 父进程读完即随目录一起回收。
    handle, path = tempfile.mkstemp(prefix="pumice-result-", suffix=".json", dir=os.getcwd())
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(payload)
    return path


def _cpu_limit_seconds() -> int:
    """读 CPU 时间上限（NFR-LIM-10 默认 180s）。父进程用同一份环境变量传下来。"""
    raw = os.environ.get("PUMICE_PARSE_CPU_SECONDS", "").strip()
    if not raw:
        return 180
    try:
        value = int(raw)
    except ValueError:
        return 180
    return value if value > 0 else 180


def main() -> int:
    protocol: TextIO = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    line = sys.stdin.readline()
    if not line:
        _log("worker.no_request")
        return 2

    try:
        request = ParseRequest.from_line(line)
    except (ValueError, KeyError, TypeError) as exc:
        _log("worker.bad_request", error=str(exc))
        return 2

    try:
        load_modules()
        # 限额必须在读文件与跑插件之前应用（NFR-LIM-10 / NFR-LIM-11）。
        apply_cpu_limit(_cpu_limit_seconds())
        data = Path(request.file_path).read_bytes()
        outcome = route(
            data,
            request.format,
            request.plugin,
            request.options,
            request.skip_engines,
        )
        result = outcome.result
    except ParseError as exc:
        # 原始文本只进内核自己的日志通道；跨进程只传稳定错误码与固定文案
        code = classify_error(exc)
        _log("worker.parse_error", code=code, error=exc.message)
        _respond(
            protocol,
            ParseResponse(ok=False, error_code=code, error_message=public_message(code)),
        )
        return 0
    except Exception as exc:  # noqa: BLE001 - 引擎不可信，任何异常都要收敛成协议内错误
        code = classify_error(exc)
        _log("worker.exception", code=code, error=repr(exc))
        _respond(
            protocol,
            ParseResponse(ok=False, error_code=code, error_message=public_message(code)),
        )
        return 0

    if outcome.error is not None:
        code = classify_error(outcome.error)
        _log("worker.parse_error", code=code, error=outcome.error.message)
        _respond(
            protocol,
            ParseResponse(
                ok=False,
                error_code=code,
                error_message=public_message(code),
                engine_events=outcome.events,
            ),
        )
        return 0

    payload = result.model_dump_json()
    if len(payload.encode("utf-8")) > request.max_inline_bytes:
        path = _write_result_file(payload)
        _log("worker.result_externalized", path=path, bytes=len(payload))
        _respond(
            protocol,
            ParseResponse(
                ok=True,
                result_path=path,
                engine_events=outcome.events,
                route_meta=outcome.telemetry,
            ),
        )
    else:
        _respond(
            protocol,
            ParseResponse(
                ok=True,
                result=result,
                engine_events=outcome.events,
                route_meta=outcome.telemetry,
            ),
        )
    return 0


def _respond(protocol: TextIO, response: ParseResponse) -> None:
    protocol.write(response.to_line() + "\n")
    protocol.flush()


if __name__ == "__main__":
    raise SystemExit(main())
