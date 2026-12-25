"""解析过程事件：路由层在逐页落地时发，宿主边读边写 DB。

## 为什么需要它

内核到宿主只有「一次请求 → 一行响应」，插件 `handler` 一次性返回
`list[PageResult]`——中途没有任何输出。所以「看着解析跑」在改动前做不到：
`tasks.progress` 只在解析**返回后**写一次，失败时根本不写。

## 通道选择

走**内核工作进程的 stderr**，每行一个 JSON 对象：

- 内核启动时已经把 fd 1 重定向到 fd 2（`kernel/worker.py`），插件往 stdout
  打的任何东西都并入 stderr——所以 stderr 里混着插件的自由文本。
- 协议行走的是另存的那份 fd 1，不受影响。所以这里用 stderr 不会污染协议。
- 不用 fd 3：`subprocess.Popen` 多开一个管道要在 `_SPAWN_KWARGS` 里加
  `pass_fds` / `preexec_fn`，而 `_spawn` 已经有 seccomp 沙箱回退路径
  （EPERM → setsid），再加一层会让「受限沙箱下能否起内核」这件事变得
  难验证。

## 为什么不用 `PUMICE_PROGRESS_FD` 之类的环境变量传专用 fd

同上：多一个 fd 就多一条失败路径。stderr 已经是现成的、已被证明能穿过
沙箱的通道。

## 行格式

```
{"event":"progress","kind":"page","page":3,"tier":0,"engine":"pdf-inspector",...}
{"event":"progress","kind":"tier","tier":1,"engine":"rapidocr","outcome":"ok",...}
```

`event == "progress"` 是本模块的标记；其他行（内核自己的 `worker.*` 日志、
插件的自由文本）一律当普通日志处理，宿主不解析。
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TextIO

logger = logging.getLogger("pumice.progress")

#: 侧信道事件的 `event` 字段值。宿主靠它把结构化进度和插件自由文本分开。
EVENT_TAG = "progress"

#: 内核发事件用的环境变量开关。不设或为空 = 不发（内核默认静默，测试与
#: `bench` 直接调 `Kernel.parse` 时不该为遥测付代价）。
ENV_ENABLE = "PUMICE_PROGRESS_EVENTS"


@dataclass(frozen=True)
class ProgressEvent:
    """一条解析过程事件。

    `kind` 决定其余字段的含义：

    - ``tier``  一档尝试结束（`outcome` / `pagesFilled` / `durationMs` …）
    - ``page``  一页落地（`page` / `engine` / `outcome` / `counts` / `durationMs`）
    - ``route`` 预路由计划（`policy` / `source` / `pages`；ADR-017，无耗时）
    - ``stage`` 阶段切换（`name` / `state`）

    `seq` 是内核内的单调序号，从 1 起。宿主用它去重与排序——多线程 worker
    可能让到达顺序和产生顺序不一致，但序号不会骗人。
    """

    kind: str
    seq: int
    fields: dict[str, Any] = field(default_factory=dict)

    def to_line(self) -> str:
        return json.dumps(
            {"event": EVENT_TAG, "kind": self.kind, "seq": self.seq, **self.fields},
            ensure_ascii=False,
            separators=(",", ":"),
        )


class ProgressEmitter:
    """路由层持有的发射器：单调序号 + 一条 stderr 行。

    **失败必须静默**：进度是遥测，遥测写不出去不能让解析失败。内核的 stderr
    可能被关掉、被重定向、被塞满——任何 `OSError` / `ValueError` 都吞掉并
    降级成 no-op（`disabled`）。
    """

    def __init__(self, stream: TextIO | None = None, enabled: bool | None = None) -> None:
        if enabled is None:
            enabled = bool(os.environ.get(ENV_ENABLE, "").strip())
        self._stream: TextIO | None = stream if enabled else None
        self._seq = 0
        self._disabled = not enabled

    @property
    def disabled(self) -> bool:
        return self._disabled

    def emit(self, kind: str, **fields: Any) -> None:
        if self._disabled or self._stream is None:
            return
        self._seq += 1
        try:
            self._stream.write(ProgressEvent(kind=kind, seq=self._seq, fields=fields).to_line() + "\n")
            self._stream.flush()
        except (OSError, ValueError) as exc:
            # 通道坏了就整个关掉，别每页都试一次。
            self._disabled = True
            logger.debug("progress.emit_disabled: %s", exc)


def make_emitter(target: ProgressEmitter | None = None) -> ProgressEmitter:
    """按环境变量决定是否发射；默认写 stderr。

    路由层用它拿到发射器——**不要求调用方先构造**，避免每个 `route()` 调用点
    都要改签名。
    """
    if target is not None:
        return target
    return ProgressEmitter(stream=sys.stderr)


def parse_line(line: str) -> ProgressEvent | None:
    """把一行 stderr 解析成事件；不是本模块的行返回 None。

    非 JSON 行、JSON 但 `event` 不是 `progress` 的行、缺 `kind`/`seq` 的行
    都返回 None——内核 stderr 是共享通道，不能假设每行都是我们的。
    """
    text = line.strip()
    if not text or not text.startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("event") != EVENT_TAG:
        return None
    kind = payload.get("kind")
    seq = payload.get("seq")
    if not isinstance(kind, str) or not isinstance(seq, int):
        return None
    fields = {k: v for k, v in payload.items() if k not in ("event", "kind", "seq")}
    return ProgressEvent(kind=kind, seq=seq, fields=fields)


#: 宿主侧的回调签名：拿到一条事件就调一次。
ProgressSink = Callable[[ProgressEvent], None]


def drain(lines: list[str], sink: ProgressSink) -> int:
    """把一批 stderr 行喂给 sink，返回识别到的事件数。

    抽成函数是为了让宿主的两条路径（正常收流 / 超时后补读）共用同一套解析，
    也让单测能直接喂行而不必起子进程。
    """
    count = 0
    for line in lines:
        event = parse_line(line)
        if event is None:
            continue
        count += 1
        try:
            sink(event)
        except Exception:  # noqa: BLE001 - 遥测回调的异常不能拖垮解析
            logger.exception("progress.sink_failed")
    return count
