"""请求体解码：multipart 与 application/json 两种一等形态（ADR-011 C12）。

两者并存不是兼容层：multipart 面向文件直传，JSON 面向程序化调用。
URL 引用输入未实现——那会引入 SSRF 面，预签名 URL 的生命周期归 ADR-012 的
待决项。
"""

from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import Request
from pydantic import ValidationError
from starlette.datastructures import FormData, UploadFile

from pumice.api_models import JsonParseRequest
from pumice.config import Settings
from pumice.errors import ApiError
from pumice.plugins.formats import detect_format
from pumice.plugins.registry import (
    available,
    format_available,
    load_modules,
)
from pumice.plugins.registry import (
    get as get_plugin,
)

logger = logging.getLogger("pumice.upload")

#: multipart 的边界与头部开销的上限。声明大小超过「上限 + 这个余量」才判
#: 413——边界、Content-Disposition 这些都要占字节，卡太紧会误拒合法请求。
_MULTIPART_OVERHEAD_BYTES = 1 << 20


@dataclass(frozen=True)
class Upload:
    file_name: str
    data: bytes
    plugin: str
    format: str
    retain_source: bool = False
    options: dict[str, Any] = field(default_factory=dict)


async def read_upload(request: Request, settings: Settings) -> Upload:
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        return await _from_multipart(request, settings)
    if content_type.startswith("application/json"):
        return await _from_json(request, settings)
    raise ApiError(
        415,
        "unsupported_media_type",
        "请求体必须是 multipart/form-data 或 application/json",
    )


def build_upload(
    file_name: str,
    data: bytes,
    *,
    plugin: str | None = None,
    retain_source: bool = False,
    options: dict[str, Any] | None = None,
) -> Upload:
    """从一个已读入内存的文件构造 `Upload`（定格式、定引擎链）。

    给「批量提交」与「重解析」用——两者拿到的都是「文件名字 + 字节」，
    走同一条格式识别与插件校验路径，与单文件上传完全一致。

    公开它而不是让调用方各写一份：格式识别与插件可用性判定必须只有一处，
    否则「重解析能过的格式，重上传却报错」这类不一致迟早出现。
    """
    return _build(file_name, data, plugin, retain_source, options or {})


async def _from_multipart(request: Request, settings: Settings) -> Upload:
    # NFR-LIM-1：在解析 multipart 之前先看声明大小——`request.form()` 会把
    # 整个请求体读进来，等它返回再判 413 已经落盘了 500 MB。
    declared = request.headers.get("content-length")
    if (
        declared
        and declared.isdigit()
        and int(declared) > settings.max_upload_bytes + _MULTIPART_OVERHEAD_BYTES
    ):
        raise ApiError(413, "too_large", f"上传内容超过 {settings.max_upload_bytes} 字节上限")
    form = await request.form()
    upload = form.get("file")
    if not isinstance(upload, UploadFile):
        raise ApiError(422, "missing_file", "multipart 请求缺少 file 字段")
    size = getattr(upload, "size", None)
    if size is not None and size > settings.max_upload_bytes:
        raise ApiError(413, "too_large", f"上传内容超过 {settings.max_upload_bytes} 字节上限")
    data = await upload.read()
    plugin_hint = str(form.get("plugin") or "").strip() or None
    retain_source = _truthy(form.get("retainSource"))
    return _build(
        upload.filename or "upload",
        data,
        plugin_hint,
        retain_source,
        _form_options(form),
    )


async def _from_json(request: Request, settings: Settings) -> Upload:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.max_upload_bytes * 2:
        raise ApiError(413, "too_large", f"上传内容超过 {settings.max_upload_bytes} 字节上限")
    try:
        payload = JsonParseRequest.model_validate(await request.json())
    except (ValueError, ValidationError) as exc:
        # pydantic 的错误文本会带上输入值（可能是文件内容），不回显给调用方
        logger.warning("upload.invalid_request", extra={"error_detail": _fields(exc)})
        raise ApiError(422, "invalid_request", "请求体不合法") from None
    try:
        data = base64.b64decode(payload.contentBase64, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(422, "invalid_request", "contentBase64 不是合法的 base64") from None
    if len(data) > settings.max_upload_bytes:
        raise ApiError(413, "too_large", f"上传内容超过 {settings.max_upload_bytes} 字节上限")
    return _build(
        payload.fileName,
        data,
        payload.plugin,
        payload.retainSource,
        dict(payload.options),
    )


def _truthy(value: object) -> bool:
    """表单里的布尔值。浏览器表单只送字符串，所以 `"true"` / `"1"` 都算真。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return False


def _form_options(form: FormData) -> dict[str, Any]:
    """从 multipart 表单里取解析选项。

    表单只能送字符串，所以选项用 `options[键]=值` 的形式传。值一律当
    字符串收——插件自己判断语义（`renderLocate` 是开关，字符串 "true"
    由插件转成布尔）。这样新增选项不用改表单协议，也不会把不受控的值
    塞进引擎。
    """
    options: dict[str, Any] = {}
    for key, value in form.multi_items():
        if not key.startswith("options[") or not key.endswith("]"):
            continue
        name = key[len("options[") : -1].strip()
        if not name:
            continue
        options[name] = value if isinstance(value, str) else str(value)
    return options


def _fields(exc: Exception) -> str:
    """只留字段位置与错误类型，不留输入值。"""
    if isinstance(exc, ValidationError):
        return "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['type']}"
            for item in exc.errors()
        )
    return f"{type(exc).__name__}: {exc}"[:200]


def _build(
    file_name: str,
    data: bytes,
    plugin_hint: str | None,
    retain_source: bool = False,
    options: dict[str, Any] | None = None,
) -> Upload:
    """定格式、定引擎链。

    `plugin` 是链锁定：指定了就只走那一个引擎；不指定走整条降级链，由路由
    按页选档（ADR-005）。
    """
    load_modules()
    # 加密文档先判：它与「格式不支持」是两种不同的排障方向（NFR-AVL-8）。
    from pumice.plugins.formats import is_encrypted_container

    if is_encrypted_container(data):
        raise ApiError(422, "encrypted", "文档已加密，需要口令")
    format_id = detect_format(file_name, data)
    if not format_id:
        raise ApiError(
            415, "unsupported", f"不支持的文件类型 {Path(file_name).suffix or file_name!r}"
        )
    opts = dict(options or {})
    if plugin_hint:
        plugin = get_plugin(plugin_hint)  # 未注册的插件 → 415 unsupported
        if format_id not in plugin.formats:
            raise ApiError(415, "unsupported", f"插件 {plugin_hint!r} 不支持 {format_id}")
        if not available(plugin):
            raise ApiError(415, "unsupported", f"插件 {plugin_hint!r} 的依赖尚未就绪")
        return Upload(
            file_name=file_name,
            data=data,
            plugin=plugin_hint,
            format=format_id,
            retain_source=retain_source,
            options=opts,
        )
    if not format_available(format_id):
        raise ApiError(415, "unsupported", f"没有可用引擎处理 {format_id}")
    return Upload(
        file_name=file_name,
        data=data,
        plugin="",
        format=format_id,
        retain_source=retain_source,
        options=opts,
    )
