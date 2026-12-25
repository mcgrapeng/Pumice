"""解析过程事件的契约测试（`kernel/progress.py`）。

覆盖三件消费者可见的事：

- 事件能穿过内核边界到达宿主（不是只在单进程里自嗨）；
- worker 边跑边写 `tasks.progress`，失败时也写（失败恰恰是操作员最需要
  看过程的时刻——改动前 `_fail` 只写指标与日志，`progress` 是空的）；
- 进度通道的故障不能拖垮解析（遥测不是主路径）。
"""

from __future__ import annotations

import io
import os
import shutil
import time
from pathlib import Path

import pytest

from pumice.kernel.progress import (
    ENV_ENABLE,
    ProgressEmitter,
    ProgressEvent,
    drain,
    parse_line,
)
from pumice.kernel.runner import Kernel
from pumice.queue import DbTaskQueue, Task
from pumice.storage import FsObjectStore
from pumice.worker import Worker


def _task(path: Path, task_id: str, fmt: str) -> Task:
    return Task(
        task_id=task_id,
        tenant_id="tenant-a",
        request_id=f"req-{task_id}",
        endpoint="/v1/jobs",
        status="notStarted",
        plugin="",
        format=fmt,
        file_name=path.name,
        input_path=str(path),
        input_bytes=path.stat().st_size,
        param_fingerprint="fp",
        created_at=time.time(),
    )


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """每个测试一个独立工作区，落在仓库内。

    **输入文件必须放在子目录里**（用 `_input`）：`Worker._cleanup` 收尾时
    `shutil.rmtree(Path(task.input_path).parent)`——它删的是输入文件的**父
    目录**（原文默认不留存，ADR-012 决策 3）。把 `a.txt` 直接放在工作区
    根下，DB 与对象存储目录会被一起删掉，随后 `_record_persist_stage` 与
    `queue.complete` 连库就报 `unable to open database file`。
    `test_worker.py` 用 `tmp_path / f"in-{task_id}" / "a.pdf"` 就是这个原因。

    落仓库内而不是 `tmp_path`：内核子进程在 seatbelt 沙箱里跑，`/private/tmp`
    下的路径在子进程存续期间对宿主不可写。
    """
    root = Path(__file__).resolve().parent.parent / ".pytest-work" / tmp_path.name
    root.mkdir(parents=True, exist_ok=True)
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _input(workspace: Path, name: str, data: bytes | str) -> Path:
    """把输入文件放进独立子目录——`_cleanup` 会删掉它的父目录。"""
    holder = workspace / f"in-{Path(name).stem}"
    holder.mkdir(parents=True, exist_ok=True)
    path = holder / name
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    return path


# ── 行格式 ──────────────────────────────────────────────────────────


def test_parse_line_only_accepts_our_events() -> None:
    """内核 stderr 是共享通道：插件自由文本、内核自己的日志都不能当事件。"""
    assert parse_line('{"event":"progress","kind":"page","seq":1,"page":0}') is not None
    for noise in (
        "",
        "   ",
        "plain plugin noise",
        "{not json",
        '{"event":"worker.no_request"}',  # 内核自己的日志
        '{"event":"progress"}',  # 缺 kind/seq
        '{"event":"progress","kind":"page"}',  # seq 不是 int
        '{"event":"progress","seq":1}',  # 缺 kind
        "[]",
        "null",
    ):
        assert parse_line(noise) is None, f"不该把 {noise!r} 当成进度事件"


def test_emitter_numbers_events_monotonically() -> None:
    """序号单调——宿主靠它去重与排序（多线程下到达顺序可能乱）。"""
    buf = io.StringIO()
    emitter = ProgressEmitter(stream=buf, enabled=True)
    emitter.emit("tier", phase="start", tier=0)
    emitter.emit("page", page=0)
    emitter.emit("tier", phase="end", tier=0)
    seqs = [parse_line(line).seq for line in buf.getvalue().splitlines()]  # type: ignore[union-attr]
    assert seqs == [1, 2, 3]


def test_emitter_defaults_to_silent() -> None:
    """不显式打开就不发——`bench` 与单测不该为遥测付代价。"""
    buf = io.StringIO()
    assert ProgressEmitter(stream=buf).disabled
    assert buf.getvalue() == ""


def test_broken_channel_disables_instead_of_raising() -> None:
    """通道坏了就整个关掉，不能每页抛一次，更不能拖垮解析。"""

    class Broken(io.StringIO):
        def write(self, _s: str) -> int:
            raise OSError("pipe closed")

    emitter = ProgressEmitter(stream=Broken(), enabled=True)
    emitter.emit("page", page=0)  # 不抛
    assert emitter.disabled
    emitter.emit("page", page=1)  # 已经关了，不再试
    assert emitter.disabled


def test_drain_skips_noise_and_survives_a_bad_sink() -> None:
    """sink 抛异常不能中断后续事件的分发。"""
    seen: list[ProgressEvent] = []

    def sink(event: ProgressEvent) -> None:
        seen.append(event)
        if event.seq == 1:
            raise RuntimeError("sink 坏了")

    lines = [
        '{"event":"progress","kind":"page","seq":1,"page":0}',
        "plugin noise",
        '{"event":"worker.exception","code":"corrupt"}',
        '{"event":"progress","kind":"page","seq":2,"page":1}',
    ]
    assert drain(lines, sink) == 2
    assert [event.seq for event in seen] == [1, 2]


# ── 穿过内核边界 ────────────────────────────────────────────────────


def test_events_cross_the_kernel_boundary(tmp_path: Path) -> None:
    """内核在子进程里，事件必须真的到宿主手里。"""
    source = tmp_path / "a.txt"
    source.write_text("第一行\n第二行\n第三行\n", encoding="utf-8")

    seen: list[ProgressEvent] = []
    result, _ = Kernel().parse("txt", "", source, progress=seen.append)

    assert result.content, "解析本身要成功"
    kinds = [event.kind for event in seen]
    assert "page" in kinds, f"没收到逐页事件：{kinds}"
    assert "tier" in kinds, f"没收到档位事件：{kinds}"

    pages = [e for e in seen if e.kind == "page"]
    assert all(isinstance(e.fields.get("page"), int) for e in pages)
    # 序号单调不减（单档位下严格递增）。
    assert [e.seq for e in seen] == sorted(e.seq for e in seen)


def test_no_sink_means_no_events(tmp_path: Path) -> None:
    """不传 sink 就不该发事件——也不该往内核 env 里塞开关。"""
    source = tmp_path / "a.txt"
    source.write_text("甲\n", encoding="utf-8")
    assert ENV_ENABLE not in os.environ
    result, _ = Kernel().parse("txt", "", source)
    assert result.content


# ── worker 边跑边写 ────────────────────────────────────────────────


def test_progress_is_written_even_when_the_parse_fails(workspace: Path) -> None:
    """失败任务的 `progress` 不能是空的。

    改动前 `_fail` 只写指标与日志，`progress` 保持 `{}`——界面在任务失败时
    拿不到「跑到第几页、哪一档炸的」，而那正是最需要看过程的时刻。
    """
    queue = DbTaskQueue(workspace / "tasks.db")
    store = FsObjectStore(workspace / "objects")
    worker = Worker(queue, Kernel(), store, concurrency=1)

    broken = _input(workspace, "bad.pdf", b"%PDF-1.7 not-a-real-pdf")
    queue.enqueue(_task(broken, "t-fail", "pdf"))

    assert worker.run_once() == 1
    task = queue.get("t-fail")
    assert task is not None
    assert task.status == "failed"

    progress = task.progress
    assert progress, "失败任务的 progress 不能为空"
    stages = {s.get("name"): s for s in progress.get("stages", [])}
    assert "parse" in stages, f"缺 parse 段：{progress}"
    assert stages["parse"]["state"] == "failed", "失败时 parse 段要标 failed，不是 running"
    assert task.event_seq > 0, "写过 progress 就该推进 event_seq（SSE 靠它推事件）"


def test_progress_records_pages_and_tiers_on_success(workspace: Path) -> None:
    queue = DbTaskQueue(workspace / "tasks.db")
    store = FsObjectStore(workspace / "objects")
    worker = Worker(queue, Kernel(), store, concurrency=1)

    source = _input(workspace, "a.txt", "甲\n乙\n丙\n")
    queue.enqueue(_task(source, "t-ok", "txt"))

    assert worker.run_once() == 1
    task = queue.get("t-ok")
    assert task is not None and task.status == "succeeded"

    progress = task.progress
    assert progress.get("pages"), f"缺逐页遥测：{progress}"
    assert progress.get("tiers"), f"缺档位遥测：{progress}"
    stages = {s.get("name"): s for s in progress.get("stages", [])}
    assert stages["parse"]["state"] == "finished"
    # 档位名必须是 `engine`——前端读它显示引擎名。
    assert all("engine" in tier for tier in progress["tiers"])


def test_concurrent_progress_writes_do_not_lose_updates(workspace: Path) -> None:
    """并发写同一个任务的 progress 不能丢更新、不能给重复的 event_seq。

    `_LiveProgress.sink` 在内核 stderr 的读线程里写，worker 主线程同时在
    `finish()` / `_record_progress` 里写同一个任务。`update_progress` 的
    读-改-写若不在一个事务里，两个写者会读到同一份 `progress` 与
    `event_seq`——后写的覆盖先写的，且两人都拿到同一个 `event_seq`
    （SSE 的 `Last-Event-ID` 续传语义就废了）。
    """
    from concurrent.futures import ThreadPoolExecutor

    queue = DbTaskQueue(workspace / "tasks.db")
    queue.enqueue(_task(_input(workspace, "a.txt", "甲\n"), "t-race", "txt"))

    writers = 40
    seqs: list[int] = []

    def write(index: int) -> int:
        seq = queue.update_progress(
            "t-race", {"stages": [{"name": f"s{index}", "state": "finished"}]}
        )
        assert seq is not None
        return seq

    with ThreadPoolExecutor(max_workers=8) as pool:
        seqs = list(pool.map(write, range(writers)))

    # event_seq 必须唯一且覆盖 1..writers——重复就意味着丢了写。
    assert sorted(seqs) == list(range(1, writers + 1)), (
        f"event_seq 有重复或缺口：{sorted(seqs)}"
    )
    task = queue.get("t-race")
    assert task is not None
    names = {stage.get("name") for stage in task.progress.get("stages", [])}
    assert names == {f"s{i}" for i in range(writers)}, f"丢了 {writers - len(names)} 段"
