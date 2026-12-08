"""引擎 × 格式维度的熔断（ADR-005）。

状态放宿主进程：内核是每任务一个新进程（ADR-001），跨任务状态放不住。内核把
每个插件的成败回报给宿主，宿主据此开关熔断；熔断打开期间该引擎×格式从能力
池里剔除。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half_open"

DEFAULT_FAILURE_THRESHOLD = 3
DEFAULT_RECOVERY_TIMEOUT_S = 30.0


@dataclass
class _Circuit:
    failures: int = 0
    opened_at: float = 0.0
    probe_at: float = 0.0


class CircuitBreaker:
    """连续 N 次失败打开，冷却后半开探测，探测成功即恢复。"""

    def __init__(
        self,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        recovery_timeout_s: float = DEFAULT_RECOVERY_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.recovery_timeout_s = recovery_timeout_s
        self._clock = clock
        self._circuits: dict[tuple[str, str], _Circuit] = {}

    def skip_list(self, format_id: str) -> tuple[str, ...]:
        """当前要跳过的插件。半开时放行一个探测，其余照跳。"""
        now = self._clock()
        skipped: list[str] = []
        for (plugin, fmt), circuit in self._circuits.items():
            if fmt != format_id:
                continue
            state = self._state_of(circuit, now)
            if state == OPEN:
                skipped.append(plugin)
            elif state == HALF_OPEN:
                if circuit.probe_at and now - circuit.probe_at < self.recovery_timeout_s:
                    skipped.append(plugin)
                else:
                    circuit.probe_at = now
        return tuple(skipped)

    def record(self, plugin: str, format_id: str, outcome: str) -> None:
        """outcome: ok / failed / unavailable / skipped。只有 ok 与 failed 改状态。"""
        circuit = self._circuits.setdefault((plugin, format_id), _Circuit())
        if outcome == "ok":
            circuit.failures = 0
            circuit.opened_at = 0.0
            circuit.probe_at = 0.0
            return
        if outcome != "failed":
            return
        circuit.failures += 1
        circuit.opened_at = self._clock()
        circuit.probe_at = 0.0

    def state(self, plugin: str, format_id: str) -> str:
        circuit = self._circuits.get((plugin, format_id))
        if circuit is None:
            return CLOSED
        return self._state_of(circuit, self._clock())

    def _state_of(self, circuit: _Circuit, now: float) -> str:
        if circuit.failures < self.failure_threshold:
            return CLOSED
        if now - circuit.opened_at >= self.recovery_timeout_s:
            return HALF_OPEN
        return OPEN
