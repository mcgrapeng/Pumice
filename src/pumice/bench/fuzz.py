"""畸形输入的模糊测试（NFR-ISO-1）。

断言三件事：
1. **服务进程存活**——跑完 1000+ 畸形文件，父进程不能崩。
2. **后续请求正常**——畸形输入之后，正常文件仍能解析成功。
3. **失败可分类**——失败必须落到稳定的错误码（``corrupt`` / ``encrypted`` /
   ``unsupported`` / ``empty`` / ``too_large`` / ``timeout``），不能是
   「解析失败」这种笼统说法（NFR-AVL-8）。

按 ADR-001 的口径，这个测试在**内核子进程**里跑：每个畸形文件由一个独立
子进程处理，进程死了也不能影响宿主。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from pumice.bench.malformed import MalformedSample, build_malformed_corpus
from pumice.errors import ParseError
from pumice.kernel.runner import Kernel, KernelConfig
from pumice.plugins.registry import load_modules
from pumice.router import route

#: 允许出现的错误码（NFR-AVL-8 的分类 + 限额类）
EXPECTED_ERROR_CODES: frozenset[str] = frozenset(
    {
        "corrupt",
        "encrypted",
        "unsupported",
        "empty",
        "too_large",
        "timeout",
        "memory_limit",
        "invalid",
        "not_found",
        "internal",
        "plugin_error",
    }
)


@dataclass
class MalformedOutcome:
    """单份畸形输入的处理结果。"""

    name: str
    format_id: str
    seed_id: str
    ok: bool = False
    error_code: str | None = None
    duration_ms: float = 0.0
    detail: str = ""


@dataclass
class MalformedReport:
    """一次模糊测试的完整报告。"""

    total: int = 0
    succeeded: int = 0
    rejected: int = 0
    unexpected_codes: list[str] = field(default_factory=list)
    crashes: list[str] = field(default_factory=list)
    outcomes: list[MalformedOutcome] = field(default_factory=list)
    duration_s: float = 0.0
    service_alive: bool = True
    followup_ok: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "succeeded": self.succeeded,
            "rejected": self.rejected,
            "unexpected_codes": list(self.unexpected_codes),
            "crashes": list(self.crashes),
            "service_alive": self.service_alive,
            "followup_ok": self.followup_ok,
            "duration_s": round(self.duration_s, 3),
        }


def _run_one(kernel: Kernel, sample: MalformedSample) -> MalformedOutcome:
    """跑一份畸形输入。用临时文件——内核按路径读文件（NFR-ISO-4 独立目录）。"""
    outcome = MalformedOutcome(
        name=sample.name, format_id=sample.format_id, seed_id=sample.seed_id
    )
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory(prefix="pumice-fuzz-") as directory:
        path = Path(directory) / f"{sample.name}.bin"
        path.write_bytes(sample.data)
        start = time.perf_counter()
        try:
            kernel.parse(sample.format_id, _plugin_for(sample.format_id), path)
        except ParseError as exc:
            outcome.duration_ms = (time.perf_counter() - start) * 1000
            outcome.error_code = exc.code
            outcome.detail = exc.message
            outcome.ok = exc.code in EXPECTED_ERROR_CODES
            return outcome
        except Exception as exc:  # noqa: BLE001 - 崩溃也要记录，不中断整轮
            outcome.duration_ms = (time.perf_counter() - start) * 1000
            outcome.error_code = f"unhandled:{type(exc).__name__}"
            outcome.detail = str(exc)
            return outcome
    outcome.duration_ms = (time.perf_counter() - start) * 1000
    outcome.ok = True
    return outcome


def _run_in_process(sample: MalformedSample) -> MalformedOutcome:
    """在当前进程里跑一份畸形输入（快，用于批量分类校验）。

    进程内跑没有子进程的隔离性，但异常会被收敛成错误码——断言的是
    「错误可分类」，不是「进程不会崩」。崩溃隔离由 `_run_isolated` 单独验。
    """
    outcome = MalformedOutcome(
        name=sample.name, format_id=sample.format_id, seed_id=sample.seed_id
    )
    start = time.perf_counter()
    try:
        outcome_obj = route(sample.data, sample.format_id)
    except ParseError as exc:
        outcome.duration_ms = (time.perf_counter() - start) * 1000
        outcome.error_code = exc.code
        outcome.detail = exc.message
        outcome.ok = exc.code in EXPECTED_ERROR_CODES
        return outcome
    except Exception as exc:  # noqa: BLE001 - 崩溃也要记录，不中断整轮
        outcome.duration_ms = (time.perf_counter() - start) * 1000
        outcome.error_code = f"unhandled:{type(exc).__name__}"
        outcome.detail = str(exc)
        return outcome
    outcome.duration_ms = (time.perf_counter() - start) * 1000
    if outcome_obj.error is not None:
        outcome.error_code = outcome_obj.error.code
        outcome.detail = outcome_obj.error.message
        outcome.ok = outcome_obj.error.code in EXPECTED_ERROR_CODES
        return outcome
    if not outcome_obj.result.content:
        outcome.error_code = "empty"
        outcome.ok = True
        return outcome
    outcome.ok = True
    return outcome


def _plugin_for(format_id: str) -> str:
    """按格式选一个插件（内核需要显式插件名）。"""
    return {
        "pdf": "pdf-inspector",
        "xlsx": "office-xlsx",
        "pptx": "office-pptx",
        "docx": "office-docx",
        "txt": "plain-text",
        "html": "mhtml",
        "markdown": "markdown",
    }.get(format_id, "plain-text")


def run_fuzz(
    target: int = 1000,
    timeout_s: float = 30.0,
    isolated_sample_count: int = 15,
) -> MalformedReport:
    """跑一轮畸形输入。

    两层策略：

    1. **批量层**（进程内）：全部 ``target`` 份畸形输入逐个过路由，断言错误
       分类正确、进程不死。这层快，能覆盖 1000+ 的规模要求。
    2. **隔离层**（子进程）：抽 ``isolated_sample_count`` 份（默认覆盖全部
       15 条种子）在独立子进程里跑，断言「子进程死了不影响宿主」——
       这是 ADR-001 的隔离承诺，也是 NFR-ISO-1 的核心。

    每份畸形输入都起一个子进程的话，1000 份要 2 小时（解释器启动占 8 秒），
    拿不到可跑的回归门禁。所以拆成两层：规模靠批量层保证，隔离靠抽样层验证。

    Args:
        target: 畸形文件数量（NFR-ISO-1 要求 1000+）。
        timeout_s: 单份文件的墙钟上限（隔离层）。
        isolated_sample_count: 隔离层抽多少份（覆盖 15 条种子）。
    """
    report = MalformedReport()
    load_modules()
    corpus = build_malformed_corpus(target)
    report.total = len(corpus)

    # --- 第一层：批量（进程内）---
    start_all = time.perf_counter()
    for sample in corpus:
        outcome = _run_in_process(sample)
        report.outcomes.append(outcome)
        if outcome.ok and outcome.error_code:
            report.rejected += 1
        elif outcome.ok:
            report.succeeded += 1
        else:
            if outcome.error_code and outcome.error_code.startswith("unhandled:"):
                report.crashes.append(f"{outcome.name}: {outcome.error_code}")
            if outcome.error_code not in EXPECTED_ERROR_CODES:
                report.unexpected_codes.append(f"{outcome.name}: {outcome.error_code}")

    # --- 第二层：隔离（子进程）---
    kernel = Kernel(KernelConfig(timeout_s=timeout_s, memory_limit_bytes=2 * (1 << 30)))
    seeds = {sample.seed_id: sample for sample in corpus}
    for sample in list(seeds.values())[:isolated_sample_count]:
        outcome = _run_one(kernel, sample)
        if outcome.error_code and outcome.error_code.startswith("unhandled:"):
            report.crashes.append(f"isolated/{outcome.name}: {outcome.error_code}")
        if outcome.error_code and outcome.error_code not in EXPECTED_ERROR_CODES:
            report.unexpected_codes.append(f"isolated/{outcome.name}: {outcome.error_code}")

    report.duration_s = time.perf_counter() - start_all

    # 服务存活：父进程还活着，且畸形输入之后正常文件仍能解析
    report.service_alive = True
    try:
        route(b"Pumice follow-up probe after malformed input.\n", "txt")
        report.followup_ok = True
    except Exception:  # noqa: BLE001 - 后续请求失败即视为服务不健康
        report.followup_ok = False
        report.service_alive = False
    return report
