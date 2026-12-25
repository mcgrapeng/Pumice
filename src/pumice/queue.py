"""任务表与队列接口（ADR-006）。

任务状态的权威存储是 DB 表：轮询、幂等查重、排障都读它。`TaskQueue` 是可插拔的
队列面，语义面收窄到五个动词（enqueue / lease / heartbeat / complete|fail / depth）。
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol

STATUS_NOT_STARTED = "notStarted"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELED = "canceled"

STATUSES = (
    STATUS_NOT_STARTED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_FAILED,
    STATUS_CANCELED,
)
TERMINAL_STATUSES = frozenset({STATUS_SUCCEEDED, STATUS_FAILED, STATUS_CANCELED})

# 状态在生命周期中的序号。任务只能沿 notStarted → running → 终态 单向
# 前进，所以序号单调不减。SSE 用它当事件 id（见 Task.status_seq）。
_STATUS_SEQ = {
    STATUS_NOT_STARTED: 1,
    STATUS_RUNNING: 2,
    STATUS_SUCCEEDED: 3,
    STATUS_FAILED: 3,
    STATUS_CANCELED: 3,
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    status TEXT NOT NULL,
    plugin TEXT NOT NULL,
    format TEXT NOT NULL,
    file_name TEXT NOT NULL,
    input_path TEXT NOT NULL,
    input_bytes INTEGER NOT NULL,
    param_fingerprint TEXT NOT NULL,
    idempotency_key TEXT,
    result_inline TEXT,
    result_ref TEXT,
    error_code TEXT,
    error_message TEXT,
    warnings TEXT NOT NULL DEFAULT '[]',
    lease_owner TEXT,
    lease_expires_at REAL,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    retain_source INTEGER NOT NULL DEFAULT 0,
    options TEXT NOT NULL DEFAULT '{}',
    event_seq INTEGER NOT NULL DEFAULT 0,
    progress TEXT NOT NULL DEFAULT '{}',
    parent_job_id TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_idempotency
    ON tasks (tenant_id, endpoint, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tasks_tenant_created
    ON tasks (tenant_id, created_at, task_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks (status);
"""

_COLUMNS = (
    "task_id, tenant_id, request_id, endpoint, status, plugin, format, file_name, "
    "input_path, input_bytes, param_fingerprint, idempotency_key, result_inline, "
    "result_ref, error_code, error_message, warnings, lease_owner, lease_expires_at, "
    "created_at, started_at, finished_at, retain_source, options, event_seq, progress, "
    "parent_job_id"
)


_PLACEHOLDERS = ",".join("?" * len(_COLUMNS.split(",")))


class DuplicateTask(Exception):
    """幂等键已被占用。`existing` 是已存在的任务行。"""

    def __init__(self, existing: Task) -> None:
        super().__init__(existing.task_id)
        self.existing = existing


@dataclass
class Task:
    task_id: str
    tenant_id: str
    request_id: str
    endpoint: str
    status: str
    plugin: str
    format: str
    file_name: str
    input_path: str
    input_bytes: int
    param_fingerprint: str
    idempotency_key: str | None = None
    result_inline: str | None = None
    result_ref: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[str] = field(default_factory=list)
    lease_owner: str | None = None
    lease_expires_at: float | None = None
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    retain_source: bool = False
    options: dict[str, Any] = field(default_factory=dict)
    #: 任务已对外可见事件的最大序号（SSE 的 `id:`，见 research/15 §3.2）。
    #: 0 表示旧任务（未写过）——对外取 `event_seq or status_seq`，与今天一致。
    event_seq: int = 0
    #: 进度/耗时快照（不进结果体，ADR-012 元数据比结果活得久）：
    #: `{stages:[], pages:[], tiers:[], metrics:{}, fallback:false}`。
    progress: dict[str, Any] = field(default_factory=dict)
    #: 重解析血缘：这次解析是从哪个任务派生的（UI 通道的重解析功能）。
    #: 空表示这是一次原始提交。派生任务与原任务是**两个独立任务**——
    #: 原任务的结果不动（排障要能看到「当时解析成什么样」），派生任务
    #: 才是新结果。
    parent_job_id: str | None = None

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    @property
    def status_seq(self) -> int:
        """状态在生命周期中的序号——用作 SSE 的事件 `id:`。

        任务状态机是固定的五态（notStarted → running → 终态），状态序号在
        同一任务内单调不减，且**与订阅次数无关**。SSE 的 `Last-Event-ID`
        要能跨重连、跨订阅者地唯一定位「推到哪里了」；如果用连接内的本地
        计数器，每次连接都从 0 开始，两个客户端会拿到相同的 id，断线重连
        的续传语义就废了。

        终态之间（succeeded/failed/canceled）序号相同——它们互斥，一个
        任务只落一个终态。

        **SSE 用 `event_seq`（任务级递增）而不是这个属性**：加了逐页/阶段
        事件后同一个状态可能对应多个事件，单靠状态序号会让 `id:` 重复。
        本属性保留为「无进度事件时的退路」。
        """
        return _STATUS_SEQ.get(self.status, 0)

    @property
    def current_event_seq(self) -> int:
        """对外可见的最大事件序号：`event_seq` 或退到 `status_seq`。

        无进度事件时两者相等（notStarted=1 / running=2 / 终态=3），与
        UG-17 上线以来行为一致；有页/阶段事件时 `event_seq` 会递增，成为
        任务级事件序号。
        """
        return max(self.event_seq, self.status_seq)


class TaskQueue(Protocol):
    """队列面。读方法命中的是同一张权威任务表。"""

    def enqueue(self, task: Task) -> Task: ...

    def lease(self, worker_id: str, batch: int = 1) -> list[Task]: ...

    def heartbeat(self, task_id: str) -> None: ...

    def complete(
        self,
        task_id: str,
        *,
        result_inline: str | None,
        result_ref: dict[str, Any] | None,
        warnings: list[str],
    ) -> None: ...

    def fail(self, task_id: str, code: str, message: str) -> None: ...

    def depth(self) -> int: ...

    def get(self, task_id: str) -> Task | None: ...

    def find_idempotent(
        self, tenant_id: str, endpoint: str, idempotency_key: str
    ) -> Task | None: ...

    def list_tasks(
        self,
        tenant_id: str,
        cursor: str | None,
        limit: int,
        *,
        status: str | None = None,
        format_id: str | None = None,
        query: str | None = None,
        order: str = "desc",
    ) -> tuple[list[Task], str | None]: ...

    def count_tasks(self, tenant_id: str) -> dict[str, Any]:
        # 逐状态计数与总字节数（文件库页头的「总数/失败 N/进行中 N」）
        ...

    def cancel(self, task_id: str) -> bool: ...

    def delete(self, task_id: str) -> bool:
        # 从任务表里彻底删掉一行。UI 通道的「删除任务」用它。
        ...

    def set_parent(self, task_id: str, parent_id: str) -> bool:
        # 记下重解析血缘。任务不存在返回 False。
        ...

    def count_active(self, tenant_id: str) -> tuple[int, int]:
        # 返回 (执行中, 排队中) 两个计数，用于租户配额判定
        ...

    def update_progress(self, task_id: str, snapshot: Mapping[str, Any]) -> int | None:
        # 写入进度/耗时快照并推进 event_seq（一次 UPDATE，原子）。
        # 返回推进后的 event_seq；任务不存在返回 None。
        ...


def _migrate(conn: sqlite3.Connection) -> None:
    """补齐新版本新增的列。

    `_SCHEMA` 用 `CREATE TABLE IF NOT EXISTS`——已经存在的表不会因为改了
    声明就加上新列。升级部署时旧库还在，缺列会让 INSERT 直接报错。

    SQLite 的 `ALTER TABLE ADD COLUMN` 不支持 `IF NOT EXISTS`，所以先查
    `PRAGMA table_info` 再决定要不要加。加列必须是幂等的——每次启动都跑。
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
    if "retain_source" not in columns:
        conn.execute(
            "ALTER TABLE tasks ADD COLUMN retain_source INTEGER NOT NULL DEFAULT 0"
        )
    if "options" not in columns:
        conn.execute("ALTER TABLE tasks ADD COLUMN options TEXT NOT NULL DEFAULT '{}'")
    if "event_seq" not in columns:
        conn.execute("ALTER TABLE tasks ADD COLUMN event_seq INTEGER NOT NULL DEFAULT 0")
    if "progress" not in columns:
        conn.execute("ALTER TABLE tasks ADD COLUMN progress TEXT NOT NULL DEFAULT '{}'")
    if "parent_job_id" not in columns:
        conn.execute("ALTER TABLE tasks ADD COLUMN parent_job_id TEXT")


class DbTaskQueue:
    """SQLite 实现。零外部依赖，任务状态跨进程共享。"""

    def __init__(self, db_path: Path, lease_s: float = 60.0) -> None:
        self.db_path = Path(db_path)
        self.lease_s = lease_s
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            _migrate(conn)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def enqueue(self, task: Task) -> Task:
        try:
            with self._connect() as conn:
                conn.execute(
                    f"INSERT INTO tasks ({_COLUMNS}) VALUES ({_PLACEHOLDERS})",
                    _row_values(task),
                )
        except sqlite3.IntegrityError:
            existing = self.find_idempotent(
                task.tenant_id, task.endpoint, task.idempotency_key or ""
            )
            if existing is None:
                raise
            raise DuplicateTask(existing) from None
        return task

    def lease(self, worker_id: str, batch: int = 1) -> list[Task]:
        now = time.time()
        expires_at = now + self.lease_s
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(
                    "SELECT task_id FROM tasks WHERE status = ? OR "
                    "(status = ? AND lease_expires_at IS NOT NULL AND lease_expires_at < ?) "
                    "ORDER BY created_at LIMIT ?",
                    (STATUS_NOT_STARTED, STATUS_RUNNING, now, batch),
                ).fetchall()
                leased: list[Task] = []
                for row in rows:
                    conn.execute(
                        "UPDATE tasks SET status = ?, lease_owner = ?, lease_expires_at = ?, "
                        "started_at = COALESCE(started_at, ?) WHERE task_id = ?",
                        (STATUS_RUNNING, worker_id, expires_at, now, row["task_id"]),
                    )
                    task = self.get(row["task_id"])
                    if task is not None:
                        leased.append(task)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return leased

    def heartbeat(self, task_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET lease_expires_at = ? WHERE task_id = ? AND status = ?",
                (time.time() + self.lease_s, task_id, STATUS_RUNNING),
            )

    def complete(
        self,
        task_id: str,
        *,
        result_inline: str | None,
        result_ref: dict[str, Any] | None,
        warnings: list[str],
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET status = ?, result_inline = ?, result_ref = ?, "
                "warnings = ?, finished_at = ?, lease_owner = NULL, lease_expires_at = NULL "
                "WHERE task_id = ? AND status = ?",
                (
                    STATUS_SUCCEEDED,
                    result_inline,
                    json.dumps(result_ref, ensure_ascii=False) if result_ref else None,
                    json.dumps(warnings, ensure_ascii=False),
                    time.time(),
                    task_id,
                    STATUS_RUNNING,
                ),
            )

    def fail(self, task_id: str, code: str, message: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET status = ?, error_code = ?, error_message = ?, "
                "finished_at = ?, lease_owner = NULL, lease_expires_at = NULL "
                "WHERE task_id = ? AND status = ?",
                (STATUS_FAILED, code, message, time.time(), task_id, STATUS_RUNNING),
            )

    def depth(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM tasks WHERE status IN (?, ?)",
                (STATUS_NOT_STARTED, STATUS_RUNNING),
            ).fetchone()
        return int(row["n"])

    def get(self, task_id: str) -> Task | None:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        return _to_task(row) if row else None

    def find_idempotent(
        self, tenant_id: str, endpoint: str, idempotency_key: str
    ) -> Task | None:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM tasks WHERE tenant_id = ? AND endpoint = ? "
                "AND idempotency_key = ?",
                (tenant_id, endpoint, idempotency_key),
            ).fetchone()
        return _to_task(row) if row else None

    def list_tasks(
        self,
        tenant_id: str,
        cursor: str | None,
        limit: int,
        *,
        status: str | None = None,
        format_id: str | None = None,
        query: str | None = None,
        order: str = "desc",
    ) -> tuple[list[Task], str | None]:
        """列出本租户的任务。

        `order` 默认 **desc（最新的在前）**——旧的升序实现让首屏永远看不到
        刚上传的文件（`fetchJobs(50)` 拿到的是最早的 50 条）。游标语义跟着
        排序方向走：desc 时往下翻是用 `created_at < anchor` 而不是 `>`。

        筛选三件：`status`（任务状态）、`format_id`（格式 id）、`query`
        （文件名子串，大小写不敏感）——文件库页头的过滤与搜索吃这三个。
        """
        limit = max(1, min(limit, 200))
        descending = order.lower() != "asc"
        params: list[Any] = [tenant_id]
        where = "tenant_id = ?"
        if status:
            where += " AND status = ?"
            params.append(status)
        if format_id:
            where += " AND format = ?"
            params.append(format_id)
        if query:
            where += " AND file_name LIKE ? ESCAPE '\\'"
            escaped = (
                query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            )
            params.append(f"%{escaped}%")
        if cursor:
            anchor = self.get(cursor)
            if anchor is None:
                return [], None
            op = "<" if descending else ">"
            where += f" AND (created_at {op} ? OR (created_at = ? AND task_id {op} ?))"
            params += [anchor.created_at, anchor.created_at, anchor.task_id]
        direction = "DESC" if descending else "ASC"
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM tasks WHERE {where} "
                f"ORDER BY created_at {direction}, task_id {direction} LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
        tasks = [_to_task(row) for row in rows[:limit]]
        next_cursor = tasks[-1].task_id if len(rows) > limit and tasks else None
        return tasks, next_cursor

    def count_tasks(self, tenant_id: str) -> dict[str, Any]:
        """本租户的任务统计（文件库页头的计数）。

        一条 GROUP BY 搞定；`totalBytes` 用 SUM 算，给「一共存了多少」这
        类展示用。空库也会返回全部 0 的字典，调用方不用判空。
        """
        counts = {name: 0 for name in STATUSES}
        by_format: dict[str, int] = {}
        total = 0
        total_bytes = 0
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n, COALESCE(SUM(input_bytes), 0) AS b "
                "FROM tasks WHERE tenant_id = ? GROUP BY status",
                (tenant_id,),
            ).fetchall()
            fmt_rows = conn.execute(
                "SELECT format, COUNT(*) AS n FROM tasks WHERE tenant_id = ? "
                "GROUP BY format",
                (tenant_id,),
            ).fetchall()
        for row in fmt_rows:
            by_format[str(row["format"])] = int(row["n"])
        for row in rows:
            name = str(row["status"])
            n = int(row["n"])
            if name in counts:
                counts[name] = n
            total += n
            total_bytes += int(row["b"])
        return {
            "total": total,
            "byStatus": counts,
            "byFormat": by_format,
            "totalBytes": total_bytes,
            "active": counts.get(STATUS_RUNNING, 0) + counts.get(STATUS_NOT_STARTED, 0),
        }

    def cancel(self, task_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE tasks SET status = ?, finished_at = ?, lease_owner = NULL, "
                "lease_expires_at = NULL WHERE task_id = ? AND status IN (?, ?)",
                (
                    STATUS_CANCELED,
                    time.time(),
                    task_id,
                    STATUS_NOT_STARTED,
                    STATUS_RUNNING,
                ),
            )
        return cur.rowcount > 0

    def delete(self, task_id: str) -> bool:
        """从任务表里删掉一行。

        只删**终态**任务——还在跑的任务删了，worker 手里的租约会悬着，
        它的 lease 到期后会被重新领走，却已经找不到任务行，落不了结果。
        运行中的任务要删，先 cancel（它会落成 canceled 终态），再删。
        """
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM tasks WHERE task_id = ? AND status IN (?, ?, ?)",
                (
                    task_id,
                    STATUS_SUCCEEDED,
                    STATUS_FAILED,
                    STATUS_CANCELED,
                ),
            )
        return cur.rowcount > 0

    def set_parent(self, task_id: str, parent_id: str) -> bool:
        """记下重解析血缘：``task_id`` 是从 ``parent_id`` 派生的。"""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE tasks SET parent_job_id = ? WHERE task_id = ?",
                (parent_id, task_id),
            )
        return cur.rowcount > 0

    def count_active(self, tenant_id: str) -> tuple[int, int]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT "
                "SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS running, "
                "SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS queued "
                "FROM tasks WHERE tenant_id = ? AND status IN (?, ?)",
                (
                    STATUS_RUNNING,
                    STATUS_NOT_STARTED,
                    tenant_id,
                    STATUS_RUNNING,
                    STATUS_NOT_STARTED,
                ),
            ).fetchone()
        return int(row["running"] or 0), int(row["queued"] or 0)

    def update_progress(
        self, task_id: str, snapshot: Mapping[str, Any]
    ) -> int | None:
        """写入进度/耗时快照并推进 `event_seq`（一个事务内读-改-写）。

        返回推进后的 `event_seq`；任务不存在返回 None。`snapshot` 与已有内容
        浅合并（`stages` 按段名合并、保留既有段），`event_seq` 每次 +1——
        SSE 的 `id:` 就取这个值。

        **必须在一个事务里**：`_connect` 用 `isolation_level=None`（自动提交），
        裸的 SELECT + UPDATE 是两个事务，两个写者会读到同一份 `progress` 与
        `event_seq`，后写的覆盖先写的——丢更新，且两人都拿到同一个
        `event_seq`（SSE 的 `Last-Event-ID` 续传语义就废了）。

        这不是理论风险：`_LiveProgress.sink` 在内核 stderr 的读线程里写，
        worker 主线程同时在 `finish()` / `_record_progress` 里写同一个任务。
        `BEGIN IMMEDIATE` 让第二个写者等锁，与 `lease()` 同一模式。
        """
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT progress, event_seq FROM tasks WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return None
                merged = json.loads(row["progress"] or "{}")
                # `stages` 逐段追加而不是整体覆盖：阶段耗时是分批写的（read/parse 在
                # 解析后，persist 在落盘后），浅合并会把前两段冲掉。
                incoming_stages = snapshot.get("stages")
                if isinstance(incoming_stages, list):
                    existing = merged.get("stages")
                    by_name = {
                        str(item.get("name")): item
                        for item in (existing if isinstance(existing, list) else [])
                        if isinstance(item, dict)
                    }
                    for item in incoming_stages:
                        if isinstance(item, dict) and item.get("name"):
                            by_name[str(item["name"])] = item
                    merged.update(snapshot)
                    merged["stages"] = list(by_name.values())
                else:
                    merged.update(snapshot)
                seq = int(row["event_seq"] or 0) + 1
                conn.execute(
                    "UPDATE tasks SET progress = ?, event_seq = ? WHERE task_id = ?",
                    (json.dumps(merged, ensure_ascii=False), seq, task_id),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return seq


def _row_values(task: Task) -> tuple[Any, ...]:
    return (
        task.task_id,
        task.tenant_id,
        task.request_id,
        task.endpoint,
        task.status,
        task.plugin,
        task.format,
        task.file_name,
        task.input_path,
        task.input_bytes,
        task.param_fingerprint,
        task.idempotency_key,
        task.result_inline,
        json.dumps(task.result_ref, ensure_ascii=False) if task.result_ref else None,
        task.error_code,
        task.error_message,
        json.dumps(task.warnings, ensure_ascii=False),
        task.lease_owner,
        task.lease_expires_at,
        task.created_at,
        task.started_at,
        task.finished_at,
        1 if task.retain_source else 0,
        json.dumps(task.options, ensure_ascii=False),
        task.event_seq,
        json.dumps(task.progress, ensure_ascii=False),
        task.parent_job_id,
    )


def _to_task(row: sqlite3.Row) -> Task:
    return Task(
        task_id=row["task_id"],
        tenant_id=row["tenant_id"],
        request_id=row["request_id"],
        endpoint=row["endpoint"],
        status=row["status"],
        plugin=row["plugin"],
        format=row["format"],
        file_name=row["file_name"],
        input_path=row["input_path"],
        input_bytes=int(row["input_bytes"]),
        param_fingerprint=row["param_fingerprint"],
        idempotency_key=row["idempotency_key"],
        result_inline=row["result_inline"],
        result_ref=json.loads(row["result_ref"]) if row["result_ref"] else None,
        error_code=row["error_code"],
        error_message=row["error_message"],
        warnings=json.loads(row["warnings"] or "[]"),
        lease_owner=row["lease_owner"],
        lease_expires_at=row["lease_expires_at"],
        created_at=float(row["created_at"]),
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        retain_source=bool(row["retain_source"]),
        options=json.loads(row["options"] or "{}"),
        event_seq=int(row["event_seq"] or 0),
        progress=json.loads(row["progress"] or "{}"),
        parent_job_id=row["parent_job_id"],
    )
