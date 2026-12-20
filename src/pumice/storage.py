"""对象存储抽象（ADR-012）。

语义面收窄到 put / get / delete / exists。`fs` 是零依赖 fallback，`s3` 对接
S3 兼容端点（MinIO、客户自有存储）。key 全部由服务端生成，用户提供的文件名
只作展示，永不进 key（NFR-SEC-7）。
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from pathlib import Path
from urllib.parse import quote


class ObjectStore(ABC):
    @abstractmethod
    def put(self, key: str, data: bytes) -> None: ...

    @abstractmethod
    def get(self, key: str) -> bytes: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...


def result_key(tenant_id: str, task_id: str) -> str:
    """结果对象的 key。服务端生成，租户与任务都是服务端派生的（ADR-012 决策 3）。"""
    return f"results/{quote(tenant_id, safe='')}/{task_id}.json"


def source_key(tenant_id: str, task_id: str) -> str:
    """原始文档的 key。与结果分前缀存（ADR-012 决策 3）。

    原始文档是客户最敏感的数据，默认不留存——只有请求方显式要
    `retainSource` 时才落这个前缀，且保留期与结果一致。
    """
    return f"inputs/{quote(tenant_id, safe='')}/{task_id}"


def render_key(tenant_id: str, task_id: str) -> str:
    """渲染视图的 key——把原文渲染成的 PDF。

    Office 文档（docx/xlsx/pptx）没有固定页面，原文无法像 PDF 那样在
    浏览器里直接渲染，坐标也就无处对照。把原文渲染成 PDF 后，坐标与
    页面就一一对应了：渲染页的归一化坐标 = 渲染定位算出的坐标。

    与原文同前缀同保留期——它就是原文的一种视图，不该比原文活得久。
    """
    return f"inputs/{quote(tenant_id, safe='')}/{task_id}.render.pdf"


def safe_key(key: str) -> str:
    """把 key 收敛到安全形状：拒绝穿越，段内特殊字符做百分号编码。

    编码保持单射——两个不同的租户名不会落到同一个对象路径上。
    """
    parts: list[str] = []
    for part in key.strip().split("/"):
        if part in ("", ".", ".."):
            continue
        parts.append(quote(part, safe=""))
    if not parts:
        raise ValueError(f"非法对象 key：{key!r}")
    return "/".join(parts)


class FsObjectStore(ObjectStore):
    """本地文件系统实现。单副本部署的默认值。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = self.root / safe_key(key)
        root = self.root.resolve()
        if not str(path.resolve()).startswith(str(root)):
            raise ValueError(f"对象 key 越界：{key!r}")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).exists()


class S3ObjectStore(ObjectStore):
    """S3 兼容端点实现。凭据只从环境变量注入（NFR-SEC-5）。"""

    def __init__(
        self,
        bucket: str,
        endpoint: str | None = None,
        region: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
    ) -> None:
        import boto3

        self.bucket = bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
        )

    def put(self, key: str, data: bytes) -> None:
        self._client.put_object(Bucket=self.bucket, Key=safe_key(key), Body=data)

    def get(self, key: str) -> bytes:
        response = self._client.get_object(Bucket=self.bucket, Key=safe_key(key))
        return response["Body"].read()

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=safe_key(key))

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self._client.head_object(Bucket=self.bucket, Key=safe_key(key))
        except ClientError:
            return False
        return True


def build_store(
    backend: str,
    root: Path,
    *,
    bucket: str | None = None,
    endpoint: str | None = None,
    region: str | None = None,
    access_key_id: str | None = None,
    secret_access_key: str | None = None,
) -> ObjectStore:
    if backend == "fs":
        return FsObjectStore(root)
    if backend == "s3":
        if not bucket:
            raise ValueError("s3 后端必须配置 PUMICE_S3_BUCKET")
        return S3ObjectStore(
            bucket=bucket,
            endpoint=endpoint,
            region=region,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
        )
    raise ValueError(f"未知对象存储后端 {backend!r}")
