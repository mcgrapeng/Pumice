"""UI 会话：让操作台不用碰 API Key。

**为什么需要**：ADR-007 定了「认证必填，未认证默认拒绝」。但 `/ui/` 是给人
用的操作台——让人在浏览器里粘贴 API Key 既难用也不该（Key 是机器对机器的
凭证，贴进浏览器就等于把凭证交给每个能打开页面的人）。

所以给 UI 一条独立的凭证路径：服务端签发 **HttpOnly 会话 cookie**，绑定
**一个**租户。API 端点的契约完全不变（仍接受 API Key / Bearer），只是多
认一种凭证：UI 会话。

**威胁模型没有放松**：

- 会话绑定单一租户 → 跨租户隔离照旧（ADR-007 决策 2）。
- 凭证不出现在 JS 里（HttpOnly）→ 页面里的 XSS 拿不到会话。
- ``SameSite=Strict`` → 跨站请求根本不带 cookie，CSRF 失活。
- 非安全方法额外校验 ``Origin`` 同源（同站不同源也挡住）。
- 会话密钥存在数据目录（0600），重启后会话仍然有效；删掉即失效。
- **显式可关**：``auth.json`` 的 ``ui.enabled=false`` 时不签发会话。

会话不是长期凭证：它绑定部署实例，不是绑定某个人。客户内网部署、界面在
网关后面，这个取舍是合理的——真要按人审计，走 API Key/JWT 那条路。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

COOKIE_NAME = "pumice_ui"
DEFAULT_TTL_S = 24 * 3600
_SECRET_BYTES = 32


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


@dataclass(frozen=True)
class UiSession:
    """UI 会话的签发与校验。

    令牌形如 ``base64url(tenant_id:签发时间:base64url(签名))``。签名覆盖
    前两段，校验时重算并常量时间比较。
    """

    secret: bytes
    tenant_id: str
    ttl_s: int = DEFAULT_TTL_S

    def mint(self, now: float | None = None) -> str:
        issued = int(now if now is not None else time.time())
        payload = f"{self.tenant_id}:{issued}"
        signature = hmac.new(self.secret, payload.encode("utf-8"), hashlib.sha256).digest()
        return _b64(f"{payload}:{_b64(signature)}".encode("utf-8"))

    def verify(self, token: str | None, now: float | None = None) -> str | None:
        """校验令牌，返回它绑定的租户 id；无效或过期返回 ``None``。

        租户 id 从令牌里读**不可信**——它必须与签名覆盖的内容一致才作数。
        """
        if not token:
            return None
        try:
            decoded = _unb64(token).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
        parts = decoded.split(":")
        if len(parts) != 3:
            return None
        tenant_id, issued_raw, signature_raw = parts
        if not tenant_id:
            return None
        try:
            issued = int(issued_raw)
        except ValueError:
            return None
        payload = f"{tenant_id}:{issued}"
        expected = hmac.new(self.secret, payload.encode("utf-8"), hashlib.sha256).digest()
        try:
            given = _unb64(signature_raw)
        except (ValueError, UnicodeDecodeError):
            return None
        if not hmac.compare_digest(expected, given):
            return None
        current = now if now is not None else time.time()
        if current - issued > self.ttl_s:
            return None
        # 签发时间在未来：时钟偏移容忍一点，超过就当无效。
        if issued - current > 60:
            return None
        return tenant_id


def load_or_create_secret(data_dir: Path) -> bytes:
    """取会话密钥；没有就生成一个。

    密钥存在数据目录里而不是内存里：服务重启后浏览器里的会话不该失效，
    多 worker 部署时各进程也要签发同一种子。

    用 ``O_EXCL`` 落盘，避免两个进程同时生成不同密钥（那样会话会互相
    认不出来）。
    """
    path = data_dir / "ui-session.key"
    try:
        raw = path.read_bytes()
        if len(raw) >= _SECRET_BYTES:
            return raw
    except OSError:
        pass

    path.parent.mkdir(parents=True, exist_ok=True)
    secret = secrets.token_bytes(_SECRET_BYTES)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        # 别的进程刚写好——读它那份，别覆盖。
        raw = path.read_bytes()
        if len(raw) >= _SECRET_BYTES:
            return raw
        # 写坏的文件（截断）：重新生成并覆盖。
        path.write_bytes(secret)
        os.chmod(path, 0o600)
        return secret
    with os.fdopen(fd, "wb") as handle:
        handle.write(secret)
    return secret
