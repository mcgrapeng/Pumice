"""文件系统快照与写边界断言（NFR-ISO-4）。

验收口径是「快照文件系统差异断言」：解析前后对指定路径做快照，断言除任务
目录外没有变化。快照只记录路径与元信息，不读文件内容——读内容会把大文件
拖进内存，且解析器的中间产物本就该被允许存在。

写边界分两层：

1. **环境层**——`TMPDIR`/`TMP`/`TEMP` 指向任务目录，引擎写临时文件自然落在沙盒内。
2. **权限层**——任务目录 0700，同 UID 之外的路径写不进去是内核决定的；
   同 UID 可写的路径靠快照差异断言兜住（越界写会被快照发现）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class FileEntry:
    """一个文件系统条目的快照。"""

    path: str
    kind: str
    size: int
    mtime_ns: int


@dataclass
class DirSnapshot:
    """一个目录树的快照。"""

    root: str
    entries: dict[str, FileEntry] = field(default_factory=dict)

    def diff(self, other: DirSnapshot) -> dict[str, list[str]]:
        """与另一个快照比对，返回新增/删除/变化的路径。"""
        added = sorted(set(other.entries) - set(self.entries))
        removed = sorted(set(self.entries) - set(other.entries))
        changed = sorted(
            path
            for path in set(self.entries) & set(other.entries)
            if self.entries[path] != other.entries[path]
        )
        return {"added": added, "removed": removed, "changed": changed}

    def is_clean(self, other: DirSnapshot) -> bool:
        """两个快照是否完全一致（无新增、删除、变化）。"""
        return not any(self.diff(other).values())


def snapshot_dir(root: str | Path, *, follow_symlinks: bool = False) -> DirSnapshot:
    """对目录树做快照。

    不跟随符号链接——链接指向的目标可能在树外，跟进去会把外部状态算进来。
    """
    base = Path(root)
    snap = DirSnapshot(root=str(base))
    if not base.exists():
        return snap
    for entry in sorted(base.rglob("*")):
        try:
            if entry.is_symlink() and not follow_symlinks:
                snap.entries[str(entry)] = FileEntry(
                    path=str(entry), kind="link", size=0, mtime_ns=0
                )
                continue
            stat = entry.stat()
            kind = "dir" if entry.is_dir() else "file"
            snap.entries[str(entry)] = FileEntry(
                path=str(entry), kind=kind, size=stat.st_size, mtime_ns=stat.st_mtime_ns
            )
        except OSError:
            # 竞态删除或权限不足：记录成未知，不让快照本身成为失败源。
            snap.entries[str(entry)] = FileEntry(
                path=str(entry), kind="unknown", size=-1, mtime_ns=0
            )
    return snap


def snapshot_paths(paths: list[str | Path]) -> DirSnapshot:
    """对多个路径做合并快照。"""
    merged = DirSnapshot(root=",".join(str(p) for p in paths))
    for path in paths:
        snap = snapshot_dir(path)
        merged.entries.update(snap.entries)
    return merged


def writable_outside_workdir(
    work_dir: str | Path,
    candidates: list[str | Path],
) -> list[str]:
    """检查候选路径是否可写且不在任务目录内。

    返回实际「可写且越界」的路径列表——为空表示写边界成立。

    这不是安全边界（同 UID 的进程本来就能写同 UID 可写的地方），而是**行为
    断言**：Pumice 自己不把引擎引到工作目录之外。若客户用只读挂载或特权隔离
    收紧了权限，真正的拒绝由内核完成，本函数只负责发现 Pumice 侧的越界意图。
    """
    work = Path(work_dir).resolve()
    out: list[str] = []
    for candidate in candidates:
        path = Path(candidate)
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved == work or work in resolved.parents:
            continue
        parent = resolved.parent if resolved.parent != resolved else resolved
        if os.access(parent, os.W_OK):
            out.append(str(resolved))
    return out
