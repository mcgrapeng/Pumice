"""宿主侧熔断接线：内核回报的引擎成败喂进熔断器，并影响下一次解析。

内核是每任务一个新进程（ADR-001），跨任务状态放不住，只能由宿主汇总。
"""

from __future__ import annotations

import time
from pathlib import Path

from pumice.circuit import OPEN, CircuitBreaker
from pumice.kernel.runner import Kernel
from pumice.queue import DbTaskQueue, Task
from pumice.schema import SCHEMA_VERSION
from pumice.schema import ParsedFile, TextBlock
from pumice.storage import FsObjectStore
from pumice.worker import Worker


class _StubKernel(Kernel):
    """按脚本回报引擎事件，并记录每次收到的跳过名单。"""

    def __init__(self, events: list[dict[str, str]]) -> None:
        super().__init__()
        self.events = events
        self.skips: list[tuple[str, ...]] = []

    def parse_with_meta(  # type: ignore[override]
        self,
        format_id: str,
        plugin: str,
        file_path: str | Path,
        options: dict[str, object] | None = None,
        skip_engines: tuple[str, ...] = (),
        progress: object | None = None,
    ) -> tuple[ParsedFile, list[dict[str, str]], dict[str, object]]:
        self.skips.append(tuple(skip_engines))
        result = ParsedFile(
            schema_version=SCHEMA_VERSION,
            content=[TextBlock(page_number=0, text="内容")],
        )
        return result, list(self.events), {}

    def parse(  # type: ignore[override]
        self,
        format_id: str,
        plugin: str,
        file_path: str | Path,
        options: dict[str, object] | None = None,
        skip_engines: tuple[str, ...] = (),
    ) -> tuple[ParsedFile, list[dict[str, str]]]:
        result, events, _ = self.parse_with_meta(
            format_id, plugin, file_path, options=options, skip_engines=skip_engines
        )
        return result, events


def _task(tmp_path: Path, task_id: str) -> Task:
    source = tmp_path / f"in-{task_id}" / "a.pdf"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"%PDF-1.7")
    return Task(
        task_id=task_id,
        tenant_id="tenant-a",
        request_id=f"req-{task_id}",
        endpoint="/v1/jobs",
        status="notStarted",
        plugin="",
        format="pdf",
        file_name="a.pdf",
        input_path=str(source),
        input_bytes=8,
        param_fingerprint="fp",
        created_at=time.time(),
    )


def test_engine_failure_opens_circuit_and_next_parse_skips_engine(tmp_path):
    queue = DbTaskQueue(tmp_path / "tasks.db")
    store = FsObjectStore(tmp_path / "objects")
    kernel = _StubKernel(
        [
            {"plugin": "pdf-text", "outcome": "failed"},
            {"plugin": "tesseract", "outcome": "ok"},
        ]
    )
    breaker = CircuitBreaker(failure_threshold=1)
    worker = Worker(queue, kernel, store, breaker=breaker)

    queue.enqueue(_task(tmp_path, "t1"))
    assert worker.run_once() == 1

    assert breaker.state("pdf-text", "pdf") == OPEN
    assert kernel.skips[0] == (), "还没熔断，不该跳过任何引擎"

    queue.enqueue(_task(tmp_path, "t2"))
    assert worker.run_once() == 1

    assert kernel.skips[1] == ("pdf-text",), "熔断打开后该引擎被剔除"


def test_cross_page_table_break_reaches_the_counter(tmp_path, split_table_pdf):
    """NFR-OBS-9 的计数接线：检测器判出的断裂要真的进 page_continuity_break_total。"""
    from pumice.observability import page_continuity_break_total

    file_name, payload = split_table_pdf
    source = tmp_path / "in-split" / file_name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(payload)
    task = _task(tmp_path, "t-split")
    task.input_path = str(source)

    queue = DbTaskQueue(tmp_path / "tasks.db")
    store = FsObjectStore(tmp_path / "objects")
    worker = Worker(queue, Kernel(), store)
    before = page_continuity_break_total.labels(break_type="table", format="pdf")._value.get()

    queue.enqueue(task)
    assert worker.run_once() == 1

    after = page_continuity_break_total.labels(break_type="table", format="pdf")._value.get()
    assert after > before, "跨页表断裂没有计进指标"


def test_engine_decision_is_counted_in_metrics(tmp_path):
    """预路由决策进 engine_decision_total（ADR-017 / NFR-OBS-4），标签不含租户。"""
    from pumice.observability import engine_decision_total

    class _DecisionKernel(_StubKernel):
        def parse_with_meta(self, format_id, plugin, file_path, options=None,
                            skip_engines=(), progress=None):
            result, events, meta = super().parse_with_meta(
                format_id, plugin, file_path,
                options=options, skip_engines=skip_engines, progress=progress,
            )
            result.extra = {
                "engine__pages": {"0": "fast"},
                "engine__decision": {
                    "policy": "test",
                    "source": "fake:probe",
                    "pages": [
                        {
                            "page": 0,
                            "labels": ["text"],
                            "candidates": ["fast", "heavy"],
                            "reason": "policy:test:signal:text",
                        }
                    ],
                },
            }
            return result, events, meta

    queue = DbTaskQueue(tmp_path / "tasks.db")
    store = FsObjectStore(tmp_path / "objects")
    worker = Worker(queue, _DecisionKernel([]), store)
    before = engine_decision_total.labels(
        format="pdf", engine="fast", reason="signal:text"
    )._value.get()

    queue.enqueue(_task(tmp_path, "t-decision"))
    assert worker.run_once() == 1

    after = engine_decision_total.labels(
        format="pdf", engine="fast", reason="signal:text"
    )._value.get()
    assert after == before + 1
