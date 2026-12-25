"""内核运行器：起子进程、发请求、收结果、控超时（ADR-001 / ADR-004）。

每个任务一个子进程，子进程自成进程组。墙钟超时后先 SIGTERM、宽限期内不退再
SIGKILL，两次都作用于整个进程组——插件自己 fork 出来的子孙一并清掉。
"""

from __future__ import annotations

import errno
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from pumice.errors import ParseError
from pumice.kernel.limits import GIB, MemoryWatchdog
from pumice.kernel.progress import ENV_ENABLE, ProgressSink, parse_line
from pumice.kernel.protocol import ParseRequest, ParseResponse
from pumice.kernel.workdir import TaskWorkDir
from pumice.observability import span
from pumice.schema import ParsedFile

logger = logging.getLogger("pumice.kernel")

WORKER_MODULE = "pumice.kernel.worker"


@dataclass(frozen=True)
class KernelConfig:
    timeout_s: float = 120.0
    grace_s: float = 5.0
    result_inline_max_bytes: int = 1 << 20
    #: 解析子进程内存上限（NFR-LIM-11 默认 2GB）。0 表示不设限。
    memory_limit_bytes: int = 2 * GIB
    #: 解析子进程 CPU 时间上限（NFR-LIM-10 默认 180s）。0 表示不设限。
    cpu_limit_seconds: int = 180
    #: 外部 RSS 监视器的轮询间隔（秒）
    monitor_interval_s: float = 0.2
    #: 任务工作目录的父目录（NFR-ISO-4）。None 表示用系统临时目录。
    work_dir_base: str | None = None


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
        progress: ProgressSink | None = None,
    ) -> tuple[ParsedFile, list[dict[str, str]]]:
        """跑一次解析。返回结果与各引擎的成败事件（宿主据此喂熔断）。"""
        result, events, _ = self.parse_with_meta(
            format_id,
            plugin,
            file_path,
            options=options,
            skip_engines=skip_engines,
            progress=progress,
        )
        return result, events

    def parse_with_meta(
        self,
        format_id: str,
        plugin: str,
        file_path: str | Path,
        options: dict[str, object] | None = None,
        skip_engines: tuple[str, ...] = (),
        progress: ProgressSink | None = None,
    ) -> tuple[ParsedFile, list[dict[str, str]], dict[str, object]]:
        """同 `parse`，额外带回路由遥测（research/15 §3.4）。

        遥测单独一个返回值而不塞进 `ParsedFile`：它能回答「花了多久、
        降级了几页」，写进结果体会破坏 NFR-OFF-3 的可复现性口径。

        `progress` 是解析过程事件的回调（`kernel/progress.py`）：内核在逐页
        落地时逐条调它，宿主据此边跑边写 `tasks.progress`。不传就不发事件。
        """
        request = ParseRequest(
            plugin=plugin,
            file_path=str(file_path),
            format=format_id,
            max_inline_bytes=self.config.result_inline_max_bytes,
            options=options or {},
            skip_engines=skip_engines,
        )
        work_dirs: list[Path] = []
        with span(
            "pumice.kernel.parse",
            **{
                "pumice.format": format_id,
                "pumice.plugin": plugin,
                "pumice.kernel.timeout_s": self.config.timeout_s,
            },
        ):
            response, _ = self.exchange(request, work_dirs, progress)
        work_dir = work_dirs[0] if work_dirs else ""
        try:
            if not response.ok:
                raise _fail(
                    response.error_code or "internal",
                    response.error_message or "内核未给出失败原因",
                    response.engine_events,
                )

            result = response.result
            if response.result_path is not None:
                # 结果文件在任务目录里，必须在目录回收前读回。
                path = Path(response.result_path)
                try:
                    result = ParsedFile.model_validate_json(
                        path.read_text(encoding="utf-8")
                    )
                except (OSError, ValueError) as exc:
                    raise _fail(
                        "internal",
                        f"内核结果文件无法读取：{exc}",
                        response.engine_events,
                    ) from exc
            if result is None:
                raise _fail(
                    "internal", "内核响应既无结果也无路径", response.engine_events
                )

            # 不信任引擎的"成功"：零内容一律判失败（NFR-AVL-5）
            if not result.content:
                raise _fail("empty", "解析成功但内容为空", response.engine_events)
            return result, response.engine_events, response.route_meta
        finally:
            # NFR-ISO-4：任务目录在结果读回后回收。
            if work_dir:
                shutil.rmtree(work_dir, ignore_errors=True)

    def exchange(
        self,
        request: ParseRequest,
        work_out: list[Path] | None = None,
        progress: ProgressSink | None = None,
    ) -> tuple[ParseResponse, str]:
        """跑一次请求，返回解析后的响应与原始 stdout（后者用于校验协议通道未被污染）。

        任务工作目录（NFR-ISO-4）由本次调用创建。**调用方负责回收**：结果文件
        就落在这个目录里，读回之前不能删。目录路径通过 `work_out` 传出——
        它是父进程本地状态，不进协议。
        """
        work = TaskWorkDir(self.config.work_dir_base)
        work.create()
        # stderr 的逐行日志在 `_run` / `_pump` 里已经打过，这里不重复。
        stdout, _ = self._run(request, work, progress)
        line = stdout.strip().splitlines()[-1] if stdout.strip() else ""
        if not line:
            work.cleanup()
            raise ParseError("internal", "内核未返回响应")
        try:
            response = ParseResponse.from_line(line)
        except ValueError as exc:
            work.cleanup()
            raise ParseError("internal", f"内核响应无法解析：{exc}") from exc
        if work_out is not None:
            work_out.append(work.path)
        return response, stdout

    def _run(
        self,
        request: ParseRequest,
        work: TaskWorkDir,
        sink: ProgressSink | None = None,
    ) -> tuple[str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            part for part in (_package_root(), env.get("PYTHONPATH", "")) if part
        )
        if self.config.cpu_limit_seconds > 0:
            env["PUMICE_PARSE_CPU_SECONDS"] = str(self.config.cpu_limit_seconds)
        # NFR-ISO-4：引擎写临时文件时落在自己的任务目录里，不写到宿主临时区。
        env["TMPDIR"] = str(work.path)
        env["TMP"] = str(work.path)
        env["TEMP"] = str(work.path)
        # 解析过程事件开关。只有宿主要收才打开——`bench` 与单测不该为遥测付
        # 序列化代价，也不该往自己的 stderr 里写行。
        if sink is not None:
            env[ENV_ENABLE] = "1"
        try:
            proc = self._spawn_in(env, work.path)
        except OSError as exc:
            raise ParseError("spawn_failed", f"无法启动内核工作进程：{exc}") from exc

        watchdog = self._start_watchdog(proc)
        pump = self._pump(proc, request, sink)
        try:
            return pump.wait(self.config.timeout_s)
        except subprocess.TimeoutExpired:
            self._kill_group(proc)
            # kill 之后等读线程收尾，拿到插件已经打印的诊断信息——超时时丢掉
            # stderr 会让 NFR-OBS-2 的父子链路断在半路。**不能再调
            # `communicate()`**：读线程已经持有并消费着两个管道，它一调就撞
            # 「I/O operation on closed file」。
            pump.drain_after_kill()
            # 内存超限也是「进程被外部杀死」，必须先于超时报告——否则 NFR-LIM-11
            # 的触限原因会被笼统的 timeout 掩盖。
            self._assert_limits(request, watchdog)
            raise ParseError(
                "timeout",
                f"插件 {request.plugin!r} 超过 {self.config.timeout_s}s 未完成，进程组已终止",
            ) from None
        finally:
            if watchdog is not None:
                watchdog.stop()
                self._assert_limits(request, watchdog)

    def _pump(
        self,
        proc: subprocess.Popen[str],
        request: ParseRequest,
        sink: ProgressSink | None,
    ) -> "_Pump":
        """起两个读线程、写请求行，返回一个能等它们收尾的句柄。

        **为什么不用 `communicate()`**：它把两个管道都读到 EOF 才返回，中途
        一行都拿不到——「看着解析跑」就无从谈起。

        **为什么两个线程**：`Popen` 的两个管道各有 64KB 缓冲。内核只往 stdout
        写一行响应，但如果 stderr（插件日志 + 进度事件）写满而宿主不读，
        内核会阻塞在 write 上——死锁。所以两个管道必须并发读，不能先读完
        一个再读另一个。
        """
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []

        def read_stdout() -> None:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    stdout_lines.append(line)
            except (OSError, ValueError):
                # 进程被 kill 时管道可能在读中途断掉——已读到的行仍然有用。
                pass

        def read_stderr() -> None:
            assert proc.stderr is not None
            try:
                for line in proc.stderr:
                    stderr_lines.append(line)
                    if sink is None:
                        continue
                    event = parse_line(line)
                    if event is None:
                        continue
                    try:
                        sink(event)
                    except Exception:  # noqa: BLE001 - 遥测回调不能拖垮解析
                        logger.exception("progress.sink_failed")
            except (OSError, ValueError):
                pass

        threads = [
            threading.Thread(target=read_stdout, name="kernel-stdout", daemon=True),
            threading.Thread(target=read_stderr, name="kernel-stderr", daemon=True),
        ]
        for thread in threads:
            thread.start()

        # 请求行写不进去也要让线程收尾，否则它们挂在读上。
        try:
            proc.stdin.write(request.to_line() + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            logger.warning("kernel.stdin_write_failed: %s", exc)
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

        return _Pump(proc, threads, stdout_lines, stderr_lines)

    def _spawn_in(self, env: dict[str, str], cwd: Path) -> subprocess.Popen[str]:
        """起工作进程，cwd 落在任务目录里（NFR-ISO-4）。"""
        return _spawn(env, cwd)

    def _start_watchdog(self, proc: subprocess.Popen[str]) -> MemoryWatchdog | None:
        """起外部 RSS 监视器（NFR-ISO-3 的非 cgroup 路径）。"""
        cap = self.config.memory_limit_bytes
        if cap <= 0:
            return None
        watchdog = MemoryWatchdog(proc.pid, cap, self.config.monitor_interval_s)
        watchdog.start()
        return watchdog

    def _assert_limits(self, request: ParseRequest, watchdog: MemoryWatchdog) -> None:
        """子进程因内存超限被杀时，把原因明确报出去（NFR-LIM-11 要求显式失败）。"""
        if not watchdog.killed:
            return
        raise ParseError(
            "memory_limit",
            f"插件 {request.plugin!r} 的解析进程超出内存上限 "
            f"{watchdog.cap_bytes} 字节，已被外部监视器终止",
        )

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


class _Pump:
    """内核管道的读线程句柄：等它们收尾，或超时后让它们读完剩余内容。

    存在理由：超时路径**不能再用 `proc.communicate()`**——读线程已经在消费
    两个管道，communicate 会撞「I/O operation on closed file」。所以收尾逻辑
    跟着线程走，而不是跟着 `Popen` 走。
    """

    def __init__(
        self,
        proc: subprocess.Popen[str],
        threads: list[threading.Thread],
        stdout_lines: list[str],
        stderr_lines: list[str],
    ) -> None:
        self._proc = proc
        self._threads = threads
        self._stdout = stdout_lines
        self._stderr = stderr_lines

    def wait(self, timeout_s: float) -> tuple[str, str]:
        """等读线程读到 EOF；超时抛 `TimeoutExpired`（由调用方 kill 进程组）。"""
        deadline = time.monotonic() + timeout_s
        for thread in self._threads:
            remaining = max(0.0, deadline - time.monotonic())
            thread.join(remaining)
        if any(thread.is_alive() for thread in self._threads):
            raise subprocess.TimeoutExpired(cmd=str(self._proc.pid), timeout=timeout_s)
        self._proc.wait()
        self._log_stderr()
        return "".join(self._stdout), "".join(self._stderr)

    def drain_after_kill(self) -> None:
        """进程组已被 kill，等读线程把管道里剩下的读完。

        kill 之后管道必然 EOF，所以这里给一个宽限期就够——不是超时语义，
        不会再抛。
        """
        for thread in self._threads:
            thread.join(_DRAIN_AFTER_KILL_S)
        self._log_stderr()

    def _log_stderr(self) -> None:
        for entry in self._stderr:
            logger.info("kernel %s", entry.rstrip("\n"))


#: kill 之后等读线程收尾的宽限（秒）。管道已 EOF，通常立刻返回。
_DRAIN_AFTER_KILL_S = 2.0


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


def _spawn(env: dict[str, str], cwd: Path | None = None) -> subprocess.Popen[str]:
    """起工作进程，并让它自成进程组（ADR-001）。"""
    args = [sys.executable, "-m", WORKER_MODULE]
    try:
        return subprocess.Popen(
            args, env=env, process_group=True, cwd=str(cwd) if cwd else None, **_SPAWN_KWARGS
        )
    except OSError as exc:
        if exc.errno != errno.EPERM:
            raise
        # 受限的 seccomp/沙箱可能禁掉 setpgid。setsid 同样给子进程一个独立进程组，
        # killpg 的取消语义不变（NFR-ISO-2），因此私有化部署下也能退。
        logger.warning("setpgid 被拒绝，回退 setsid：%s", exc)
        return subprocess.Popen(
            args, env=env, start_new_session=True, cwd=str(cwd) if cwd else None, **_SPAWN_KWARGS
        )
