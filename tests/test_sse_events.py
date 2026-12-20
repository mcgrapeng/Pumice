"""SSE 事件 id 的语义。

事件 `id:` 必须是**任务级**的，不是连接内的本地计数器——否则同一任务的
两个订阅者会拿到相同的 id，浏览器带 `Last-Event-ID` 重连时续传定位就废了。
"""

from __future__ import annotations

from pumice.queue import (
    STATUS_CANCELED,
    STATUS_FAILED,
    STATUS_NOT_STARTED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    Task,
)


def _task(status: str) -> Task:
    return Task(
        task_id="t1",
        tenant_id="default",
        request_id="r1",
        endpoint="/v1/parse",
        status=status,
        plugin="txt",
        format="txt",
        file_name="a.txt",
        input_path="/tmp/a.txt",
        input_bytes=1,
        param_fingerprint="fp",
    )


def test_status_seq_increases_along_the_lifecycle() -> None:
    assert _task(STATUS_NOT_STARTED).status_seq < _task(STATUS_RUNNING).status_seq
    assert _task(STATUS_RUNNING).status_seq < _task(STATUS_SUCCEEDED).status_seq


def test_terminal_states_share_the_same_seq() -> None:
    # 一个任务只落一个终态，所以三者同序号不产生歧义。
    seqs = {
        _task(STATUS_SUCCEEDED).status_seq,
        _task(STATUS_FAILED).status_seq,
        _task(STATUS_CANCELED).status_seq,
    }
    assert len(seqs) == 1


def test_status_seq_is_independent_of_subscription_count() -> None:
    # 同一任务无论被订阅多少次，序号都由状态派生——这是断线续传的前提。
    task = _task(STATUS_RUNNING)
    assert task.status_seq == task.status_seq
    assert task.status_seq == _task(STATUS_RUNNING).status_seq
