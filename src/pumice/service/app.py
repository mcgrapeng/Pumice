"""FastAPI 接入层（M0：单个同步解析端点）。

M0 只做一条最短通路：上传 → 内核 → Core Schema。异步队列、认证、结果持久化
分别属 M1 的 ADR-006 / ADR-007 / ADR-012。
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse

from pumice import __version__
from pumice.errors import ParseError
from pumice.kernel.runner import Kernel, KernelConfig
from pumice.plugins.registry import capability_map, load_modules
from pumice.schema import ParsedFile

MAX_UPLOAD_BYTES = 64 * 1024 * 1024

_STATUS_BY_CODE = {
    "encrypted": 422,
    "corrupt": 422,
    "unsupported": 415,
    "empty": 422,
    "timeout": 504,
    "spawn_failed": 500,
    "plugin_error": 500,
    "too_large": 413,
    "internal": 500,
}

_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")

app = FastAPI(title="Pumice", version=__version__)
kernel = Kernel(KernelConfig())


@app.exception_handler(ParseError)
async def _on_parse_error(request: Request, exc: ParseError) -> JSONResponse:
    return JSONResponse(
        status_code=_STATUS_BY_CODE.get(exc.code, 500),
        content={"error": {"code": exc.code, "message": exc.message}},
    )


@app.post("/v1/parse", response_model=ParsedFile)
def parse(file: UploadFile = File(...), plugin: str | None = Form(None)) -> ParsedFile:
    try:
        load_modules()
    except ImportError as exc:
        raise ParseError("internal", f"插件模块加载失败：{exc}") from exc

    name = _safe_name(file.filename)
    suffix = Path(name).suffix.lower()
    selected = plugin or capability_map().get(suffix.lstrip("."))
    if not selected:
        raise ParseError("unsupported", f"不支持的文件类型 {suffix or name!r}")

    tmpdir = tempfile.mkdtemp(prefix="pumice-upload-")
    try:
        path = Path(tmpdir) / name
        size = path.write_bytes(file.file.read(MAX_UPLOAD_BYTES + 1))
        if size > MAX_UPLOAD_BYTES:
            raise ParseError("too_large", f"上传内容超过 {MAX_UPLOAD_BYTES} 字节上限")
        return kernel.parse(selected, path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _safe_name(raw: str | None) -> str:
    name = _UNSAFE_NAME.sub("_", Path(raw or "upload").name)
    return name or "upload"
