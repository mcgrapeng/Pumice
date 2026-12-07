"""内核运行器：起子进程、发请求、收结果、控超时（ADR-001 / ADR-004）。

每个任务一个子进程，子进程自成进程组。墙钟超时后先 SIGTERM、宽限期内不退再
SIGKILL，两次都作用于整个进程组——插件自己 fork 出来的子孙一并清掉。
"""

from __future__ import annotations

import errno
import logging
import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from pumice.errors import ParseError
from pumice.kernel.protocol import ParseRequest, ParseResponse
from pumice.schema import ParsedFile

logger = logging.getLogger("pumice.kernel")

WORKER_MODULE = "pumice.kernel.worker"


@dataclass(frozen=True)
class KernelConfig:
    timeout_s: float = 120.0
    grace_s: float = 5.0
    result_inline_max_bytes: int = 1 << 20


class Kernel:
    def __init__(self, config: KernelConfig | None = None) -> None:
        self.config = config or KernelConfig()

    def parse(
        self,
        format_id: str,
        plugin: str,
        file_path: str | Path,
        options: dict[str, object] | None = None,
        skip_engines: tuple[str, ...] = (),
    ) -> tuple[ParsedFile, list[dict[str, str]]]:
        """跑一次解析。返回结果与各引擎的成败事件（宿主据此喂熔断）。"""
        request = ParseRequest(
            plugin=plugin,
            file_path=str(file_path),
            format=format_id,
            max_inline_bytes=self.config.result_inline_max_bytes,
            options=options or {},
            skip_engines=skip_engines,
        )
        response, _ = self.exchange(request)
        if not response.ok:
            raise _fail(
                response.error_code or "internal",
                response.error_message or "内核未给出失败原因",
                response.engine_events,
            )

        result = response.result
        if response.result_path is not None:
            path = Path(response.result_path)
            try:
                result = ParsedFile.model_validate_json(path.read_text(encoding="utf-8"))
            finally:
                path.unlink(missing_ok=True)
        if result is None:
            raise _fail("internal", "内核响应既无结果也无路径", response.engine_events)

        # 不信任引擎的"成功"：零内容一律判失败（NFR-AVL-5）
        if not result.content:
            raise _fail("empty", "解析成功但内容为空", response.engine_events)
        return result, response.engine_events

    def exchange(self, request: ParseRequest) -> tuple[ParseResponse, str]:
        """跑一次请求，返回解析后的响应与原始 stdout（后者用于校验协议通道未被污染）。"""
        stdout, stderr = self._run(request)
        for entry in stderr.splitlines():
            logger.info("kernel %s", entry)
        line = stdout.strip().splitlines()[-1] if stdout.strip() else ""
        if not line:
            raise ParseError("internal", "内核未返回响应")
        try:
            return ParseResponse.from_line(line), stdout
        except ValueError as exc:
            raise ParseError("internal", f"内核响应无法解析：{exc}") from exc

    def _run(self, request: ParseRequest) -> tuple[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            part for part in (_package_root(), env.get("PYTHONPATH", "")) if part
        )
        try:
            proc = _spawn(env)
        except OSError as exc:
            raise ParseError("spawn_failed", f"无法启动内核工作进程：{exc}") from exc

        try:
            return proc.communicate(request.to_line() + "\n", timeout=self.config.timeout_s)
        except subprocess.TimeoutExpired:
            self._kill_group(proc)
            proc.communicate()
            raise ParseError(
                "timeout",
                f"插件 {request.plugin!r} 超过 {self.config.timeout_s}s 未完成，进程组已终止",
            ) from None

    def _kill_group(self, proc: subprocess.Popen[str]) -> None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            proc.kill()
            return
        try:
            proc.wait(timeout=self.config.grace_s)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=self.config.grace_s)
        except subprocess.TimeoutExpired:
            logger.error("内核进程组 SIGKILL 后仍未退出，pid=%s", proc.pid)


def _fail(
    code: str, message: str, events: list[dict[str, str]]
) -> ParseError:
    """失败也要把引擎事件带出去——宿主靠它喂熔断。"""
    error = ParseError(code, message)
    error.engine_events = list(events)  # type: ignore[attr-defined]
    return error


def _package_root() -> str:
    """包所在目录的父目录（src 布局下即 src），用于让工作进程能 import pumice。"""
    return str(Path(__file__).resolve().parent.parent.parent)


_SPAWN_KWARGS = {
    "stdin": subprocess.PIPE,
    "stdout": subprocess.PIPE,
    "stderr": subprocess.PIPE,
    "text": True,
    "encoding": "utf-8",
}


def _spawn(env: dict[str, str]) -> subprocess.Popen[str]:
    """起工作进程，并让它自成进程组（ADR-001）。"""
    args = [sys.executable, "-m", WORKER_MODULE]
    try:
        return subprocess.Popen(args, env=env, process_group=True, **_SPAWN_KWARGS)
    except OSError as exc:
        if exc.errno != errno.EPERM:
            raise
        # 受限的 seccomp/沙箱可能禁掉 setpgid。setsid 同样给子进程一个独立进程组，
        # killpg 的取消语义不变（NFR-ISO-2），因此私有化部署下也能退。
        logger.warning("setpgid 被拒绝，回退 setsid：%s", exc)
        return subprocess.Popen(args, env=env, start_new_session=True, **_SPAWN_KWARGS)
