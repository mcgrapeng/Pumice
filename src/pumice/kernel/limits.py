"""解析子进程的资源限额（NFR-LIM-10 / NFR-LIM-11 / NFR-ISO-3）。

两条限额路径，ADR-001 §已知张力 要求两条都在 CI 各测一遍：

- **Linux cgroup v2**：容器内有 cgroup 时用，内存上限由内核强制，超限走 cgroup
  的 ``memory.events``/``oom_kill``，外部无需轮询。
- **外部监视器**（macOS 开发机、无特权容器）：父进程轮询子进程 RSS，超限
  ``SIGKILL`` 整个进程组。这是 ADR-001 点名的「外部监视器路径」。

CPU 时间用 ``RLIMIT_CPU``（内核级，超限 SIGXCPU）——不依赖父进程存活。

两条路径都要能被测试观测到「谁掐杀了进程」，因此限额命中时抛
``ResourceLimitExceeded``，带上 ``limit`` / ``observed`` / ``kill_method``。
"""

from __future__ import annotations

import logging
import os
import resource
import signal
import threading
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("pumice.limits")

MIB = 1 << 20
GIB = 1 << 30

#: cgroup v2 的内存上限子系统路径（相对 cgroup 根）
_CGROUP_MEMORY_MAX = "memory.max"
_CGROUP_MEMORY_CURRENT = "memory.current"
_CGROUP_MEMORY_EVENTS = "memory.events"


class ResourceLimitExceeded(Exception):
    """资源限额命中。

    Attributes:
        limit: 命中的限额名（``memory`` / ``cpu``）
        observed: 实测值
        cap: 限额值
        kill_method: 掐杀方式（``cgroup`` / ``rss-monitor`` / ``rlimit``）
    """

    def __init__(self, limit: str, observed: float, cap: float, kill_method: str) -> None:
        super().__init__(
            f"解析进程超出 {limit} 限额：实测 {observed:.0f}，上限 {cap:.0f}（掐杀方式 {kill_method}）"
        )
        self.limit = limit
        self.observed = observed
        self.cap = cap
        self.kill_method = kill_method


@dataclass(frozen=True)
class LimitConfig:
    """子进程限额配置。默认值取自 NFR §2。"""

    memory_bytes: int = 2 * GIB
    cpu_seconds: int = 180
    #: 外部监视器的轮询间隔（秒）。取值越小，掐杀越准，父进程开销越高。
    monitor_interval_s: float = 0.2
    #: 是否启用 cgroup v2 限额（Linux 且 cgroup 可写时自动生效）
    use_cgroup: bool = True


# --------------------------------------------------------------------------
# CPU 时间：内核级 rlimit
# --------------------------------------------------------------------------


def apply_cpu_limit(cpu_seconds: int) -> None:
    """在当前进程设 ``RLIMIT_CPU``。

    必须在 fork 之前、于子进程内调用——``RLIMIT_CPU`` 是 per-process 的，
    父进程设了会影响自己。
    """
    if cpu_seconds <= 0:
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
    # hard 为 RLIM_INFINITY 时只设 soft：超 soft 后内核发 SIGXCPU，默认动作是终止。
    new_hard = hard if hard != resource.RLIM_INFINITY else cpu_seconds + 30
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, new_hard))


# --------------------------------------------------------------------------
# 外部 RSS 监视器（非 Linux / 无 cgroup 路径）
# --------------------------------------------------------------------------


def _rss_bytes(pid: int) -> int:
    """读进程 RSS（字节）。取不到返回 0——取不到不等于超限，不要误杀。"""
    try:
        with open(f"/proc/{pid}/statm", encoding="ascii") as handle:
            fields = handle.read().split()
        if len(fields) < 2:
            return 0
        return int(fields[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


def _darwin_rss_bytes(pid: int) -> int:
    """macOS 上用 ``ps`` 取 RSS（无 /proc）。"""
    try:
        import subprocess

        out = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if out.returncode != 0:
            return 0
        return int(out.stdout.strip() or 0) * 1024
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def process_rss_bytes(pid: int) -> int:
    """跨平台读进程 RSS（字节）。"""
    if os.path.exists("/proc"):
        value = _rss_bytes(pid)
        if value:
            return value
    return _darwin_rss_bytes(pid)


class MemoryWatchdog:
    """父进程侧的 RSS 监视器：超限就 SIGKILL 整个进程组。

    对应 NFR-ISO-3 的「外部手段掐杀目标进程」——宿主不会因为子进程吃满内存
    而触发内核全局 OOM。
    """

    def __init__(self, pid: int, cap_bytes: int, interval_s: float = 0.2) -> None:
        self.pid = pid
        self.cap_bytes = cap_bytes
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.peak_bytes = 0
        self.killed = False
        self.kill_method = "rss-monitor"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="pumice-rss-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            rss = process_rss_bytes(self.pid)
            if rss > self.peak_bytes:
                self.peak_bytes = rss
            if rss <= 0:
                # 进程已退出，读不到 RSS。
                continue
            if rss > self.cap_bytes:
                self.killed = True
                logger.error(
                    "子进程 RSS 超限：pid=%s rss=%.0fB cap=%.0fB，SIGKILL 进程组",
                    self.pid,
                    rss,
                    self.cap_bytes,
                )
                _kill_group(self.pid)
                return

    def check(self) -> None:
        """同步检查一次（供测试与无后台线程场景使用）。"""
        rss = process_rss_bytes(self.pid)
        if rss > self.peak_bytes:
            self.peak_bytes = rss
        if rss > self.cap_bytes:
            self.killed = True
            _kill_group(self.pid)
            raise ResourceLimitExceeded("memory", rss, self.cap_bytes, self.kill_method)


def _kill_group(pid: int) -> None:
    """SIGKILL 整个进程组（含 fork 出的子孙）。"""
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        # 进程组可能已被回收；退回到杀单进程。
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


# --------------------------------------------------------------------------
# cgroup v2（Linux）
# --------------------------------------------------------------------------


def cgroup_root() -> Path | None:
    """定位当前进程所属的 cgroup v2 目录。不可用返回 None。"""
    try:
        mount = Path("/sys/fs/cgroup/cgroup.controllers")
        if not mount.exists():
            return None
        proc = Path("/proc/self/cgroup").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    # 统一层级（cgroup v2）的格式是 "0::/path"
    for line in proc.splitlines():
        if line.startswith("0::"):
            rel = line[3:].strip()
            return Path("/sys/fs/cgroup") / rel.lstrip("/")
    return None


def cgroup_available() -> bool:
    """当前环境能否用 cgroup v2 限额。"""
    root = cgroup_root()
    if root is None:
        return False
    return (root / _CGROUP_MEMORY_MAX).exists()


def apply_cgroup_memory_limit(cap_bytes: int) -> Path | None:
    """在当前 cgroup 上设内存上限。

    只能在子进程内、fork 之后调用——子进程要把自己移进一个新的 cgroup。
    返回写入的 cgroup 路径；不可用返回 None。
    """
    root = cgroup_root()
    if root is None:
        return None
    leaf = root / f"pumice-{os.getpid()}"
    try:
        leaf.mkdir(exist_ok=True)
        (leaf / "cgroup.procs").write_text(str(os.getpid()), encoding="ascii")
        (leaf / _CGROUP_MEMORY_MAX).write_text(str(cap_bytes), encoding="ascii")
    except OSError as exc:
        logger.warning("cgroup v2 内存限额不可用：%s", exc)
        return None
    return leaf


def cgroup_oom_killed(cgroup: Path) -> bool:
    """该 cgroup 是否发生过 OOM kill。"""
    try:
        events = (cgroup / _CGROUP_MEMORY_EVENTS).read_text(encoding="utf-8")
    except OSError:
        return False
    for line in events.splitlines():
        key, _, value = line.partition(" ")
        if key in {"oom_kill", "oom"} and value.strip() not in {"0", ""}:
            return True
    return False


def cgroup_memory_peak(cgroup: Path) -> int:
    """该 cgroup 的内存峰值（字节）。"""
    try:
        return int((cgroup / "memory.peak").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0
