"""任务级工作目录（NFR-ISO-4）。

每次解析在自己的临时目录里跑，父进程创建、任务结束回收；子进程的 cwd 就落在
该目录里，插件写文件默认落在自己的沙盒内。

写边界靠 OS 权限收敛，而不是靠约定：目录建在父进程的数据目录下、权限 0700，
子进程以同 UID 运行即可写入，其他路径写不进去是内核决定的，不是插件自觉。
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

#: 任务目录名前缀——便于运维在磁盘上辨认残留。
TASK_DIR_PREFIX = "pumice-task-"

#: 任务目录权限：只有属主可读写，组与其他用户无权限。
TASK_DIR_MODE = 0o700


class TaskWorkDir:
    """一次解析任务的私有工作目录。

    用作上下文管理器；`__exit__` 无论成功失败都会清空目录。

    ```python
    with TaskWorkDir(base) as work:
        subprocess.run([...], cwd=work.path)
    ```
    """

    def __init__(self, base: str | Path | None = None) -> None:
        self._base = Path(base) if base is not None else None
        self._path: Path | None = None

    @property
    def path(self) -> Path:
        """任务目录路径。必须在进入上下文后使用。"""
        if self._path is None:
            raise RuntimeError("任务工作目录尚未创建")
        return self._path

    def create(self) -> Path:
        """创建目录（幂等）。"""
        if self._path is not None:
            return self._path
        if self._base is not None:
            self._base.mkdir(parents=True, exist_ok=True)
        path = Path(tempfile.mkdtemp(prefix=TASK_DIR_PREFIX, dir=str(self._base) if self._base else None))
        # mkdtemp 默认 0700，但显式设置一次，保证在 umask 异常时也仍是 0700。
        os.chmod(path, TASK_DIR_MODE)
        self._path = path
        return path

    def cleanup(self) -> None:
        """删除目录及其内容（幂等）。"""
        if self._path is None:
            return
        shutil.rmtree(self._path, ignore_errors=True)
        self._path = None

    def snapshot(self) -> dict[str, int]:
        """目录内文件的快照：相对路径 → 字节数。用于断言目录被清理。"""
        if self._path is None or not self._path.exists():
            return {}
        out: dict[str, int] = {}
        for entry in sorted(self._path.rglob("*")):
            if entry.is_file():
                rel = str(entry.relative_to(self._path))
                try:
                    out[rel] = entry.stat().st_size
                except OSError:
                    out[rel] = -1
        return out

    def __enter__(self) -> TaskWorkDir:
        self.create()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.cleanup()
