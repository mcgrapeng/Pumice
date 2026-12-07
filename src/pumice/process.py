"""跑外部二进制：超时即整组杀，不留孤儿进程（ADR-001 的同一条纪律）。"""

from __future__ import annotations

import os
import signal
import subprocess


class CommandTimeout(RuntimeError):
    """外部二进制超时。"""


def run(
    cmd: list[str],
    timeout: float,
    cwd: str | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """跑一个命令并等它结束。超时就杀掉整个进程组再抛 CommandTimeout。"""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc.pid)
        proc.communicate()
        raise CommandTimeout(f"{cmd[0]} 超时（{timeout}s）") from None
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
