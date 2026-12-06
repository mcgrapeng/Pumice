"""运行期配置。

秘密只从环境变量或挂载文件读，不进代码、不进镜像（NFR-SEC-5）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MIB = 1 << 20


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} 必须是整数，收到 {raw!r}") from None


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} 必须是数字，收到 {raw!r}") from None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    auth_file: Path | None = None
    max_upload_bytes: int = 500 * MIB
    sync_wait_s: float = 120.0
    result_inline_max_bytes: int = MIB
    queue_max_depth: int = 1000
    lease_s: float = 60.0
    worker_concurrency: int = 2
    embedded_worker: bool = True
    store_backend: str = "fs"
    s3_endpoint: str | None = None
    s3_bucket: str | None = None
    s3_region: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    garble_ratio_ceiling: float = 0.02

    @property
    def db_path(self) -> Path:
        return self.data_dir / "pumice.db"

    @property
    def work_dir(self) -> Path:
        return self.data_dir / "work"

    @property
    def object_dir(self) -> Path:
        return self.data_dir / "objects"

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(
            os.environ.get("PUMICE_DATA_DIR", Path.home() / ".local" / "share" / "pumice")
        ).expanduser()
        auth_raw = os.environ.get("PUMICE_AUTH_FILE", "").strip()
        return cls(
            data_dir=data_dir,
            auth_file=Path(auth_raw).expanduser() if auth_raw else None,
            max_upload_bytes=_env_int("PUMICE_MAX_UPLOAD_BYTES", 500 * MIB),
            sync_wait_s=_env_float("PUMICE_SYNC_WAIT_S", 120.0),
            result_inline_max_bytes=_env_int("PUMICE_RESULT_INLINE_MAX_BYTES", MIB),
            queue_max_depth=_env_int("PUMICE_QUEUE_MAX_DEPTH", 1000),
            lease_s=_env_float("PUMICE_LEASE_S", 60.0),
            worker_concurrency=_env_int("PUMICE_WORKER_CONCURRENCY", 2),
            embedded_worker=_env_bool("PUMICE_EMBEDDED_WORKER", True),
            store_backend=os.environ.get("PUMICE_STORE", "fs").strip().lower(),
            s3_endpoint=os.environ.get("PUMICE_S3_ENDPOINT") or None,
            s3_bucket=os.environ.get("PUMICE_S3_BUCKET") or None,
            s3_region=os.environ.get("PUMICE_S3_REGION") or None,
            s3_access_key_id=os.environ.get("PUMICE_S3_ACCESS_KEY_ID") or None,
            s3_secret_access_key=os.environ.get("PUMICE_S3_SECRET_ACCESS_KEY") or None,
            garble_ratio_ceiling=_env_float("PUMICE_GARBLE_RATIO_CEILING", 0.02),
        )
