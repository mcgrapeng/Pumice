"""双模式认证与租户解析（ADR-007）。

凭证两种：静态 API Key（`X-Pumice-Api-Key`）与 Bearer JWT（本地验签，零出网）。
租户只由服务端从凭证派生，客户端自报的 tenant 一律忽略。
"""

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass
from pathlib import Path

import jwt

from pumice.errors import ApiError

DEFAULT_ALGORITHMS = ("RS256",)
DEFAULT_LEEWAY_SECONDS = 30


@dataclass(frozen=True)
class Identity:
    """一次调用的身份。`principal` 是可入库的标识，绝不含凭证明文。"""

    tenant_id: str
    principal: str
    kind: str


@dataclass(frozen=True)
class UiAccess:
    """UI 操作台的访问方式。

    - ``tenant_id``：UI 会话绑定的租户。跨租户隔离照旧（ADR-007 决策 2）。
    - ``enabled``：是否开放 UI。为 False 时 ``/ui/`` 不签发会话。
    """

    tenant_id: str
    enabled: bool = True


@dataclass(frozen=True)
class TenantQuota:
    max_concurrent_tasks: int = 4
    max_queued_tasks: int = 100


class Authenticator:
    def __init__(
        self,
        api_keys: dict[str, tuple[str, str]] | None = None,
        jwks: dict[str, str] | None = None,
        tenant_claim: str = "tenant_id",
        tenant_map: dict[str, str] | None = None,
        algorithms: tuple[str, ...] = DEFAULT_ALGORITHMS,
        audience: str | list[str] | None = None,
        issuer: str | list[str] | None = None,
        leeway_seconds: int = DEFAULT_LEEWAY_SECONDS,
        quotas: dict[str, TenantQuota] | None = None,
        ui: UiAccess | None = None,
    ) -> None:
        self.api_keys = api_keys or {}
        self.jwks = jwks or {}
        self.tenant_claim = tenant_claim
        self.tenant_map = tenant_map or {}
        self.algorithms = tuple(algorithms)
        self.audience = audience
        self.issuer = issuer
        self.leeway_seconds = leeway_seconds
        self.quotas = quotas or {}
        self.ui = ui
        if self.jwks and not (self.audience and self.issuer):
            # 配了验签公钥却没配签发方/受众 = 任何签发方的令牌都放行。启动即失败，
            # 不在请求路径上降级。
            raise ValueError("配置了 jwks 就必须配置 issuer 与 audience")

    @classmethod
    def from_file(cls, path: Path) -> Authenticator:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        api_keys = {
            key: (str(entry.get("tenant_id", "")), str(entry.get("label", "")))
            for key, entry in (payload.get("api_keys") or {}).items()
        }
        jwks = {
            kid: str(entry["public_key_pem"])
            for kid, entry in (payload.get("jwks") or {}).items()
        }
        jwt_cfg = payload.get("jwt") or {}
        quotas = {
            tenant_id: TenantQuota(
                max_concurrent_tasks=int(cfg.get("max_concurrent_tasks", 4)),
                max_queued_tasks=int(cfg.get("max_queued_tasks", 100)),
            )
            for tenant_id, cfg in (payload.get("tenants") or {}).items()
        }
        ui_cfg = payload.get("ui") or {}
        ui = None
        if ui_cfg:
            ui = UiAccess(
                tenant_id=str(ui_cfg.get("tenant_id") or ""),
                enabled=bool(ui_cfg.get("enabled", True)),
            )
        return cls(
            api_keys=api_keys,
            jwks=jwks,
            tenant_claim=str(jwt_cfg.get("tenant_claim", "tenant_id")),
            tenant_map={
                str(k): str(v) for k, v in (jwt_cfg.get("tenant_map") or {}).items()
            },
            algorithms=tuple(jwt_cfg.get("algorithms") or DEFAULT_ALGORITHMS),
            audience=jwt_cfg.get("audience"),
            issuer=jwt_cfg.get("issuer"),
            leeway_seconds=int(jwt_cfg.get("leeway_seconds", DEFAULT_LEEWAY_SECONDS)),
            quotas=quotas,
            ui=ui,
        )

    def authenticate(
        self, api_key: str | None, authorization: str | None
    ) -> Identity:
        bearer = _bearer_token(authorization)
        if api_key and bearer:
            raise ApiError(
                400,
                "ambiguous_credentials",
                "同一请求只允许携带一种凭证：API Key 或 Bearer",
            )
        if api_key:
            return self._by_api_key(api_key)
        if bearer:
            return self._by_bearer(bearer)
        raise ApiError(401, "missing_credentials", "缺少凭证")

    def quota(self, tenant_id: str) -> TenantQuota:
        return self.quotas.get(tenant_id, TenantQuota())

    def known_tenants(self) -> set[str]:
        """这个部署里出现过的所有租户 id。

        来自 api_keys 的绑定与显式的租户配额表。UI 会话要绑定一个租户，
        推导时用它——只看配额表会漏掉「配了 Key 但没配配额」的部署。
        """
        tenants = set(self.quotas)
        for tenant_id, _ in self.api_keys.values():
            if tenant_id:
                tenants.add(tenant_id)
        return tenants

    def _by_api_key(self, candidate: str) -> Identity:
        for known, (tenant_id, label) in self.api_keys.items():
            if hmac.compare_digest(known, candidate):
                if not tenant_id:
                    raise ApiError(401, "invalid_credentials", "凭证未绑定租户")
                return Identity(
                    tenant_id=tenant_id,
                    principal=f"apikey:{label or tenant_id}",
                    kind="apikey",
                )
        raise ApiError(401, "invalid_credentials", "凭证无效")

    def _by_bearer(self, token: str) -> Identity:
        if not self.jwks:
            raise ApiError(401, "invalid_credentials", "未配置验签公钥")
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.PyJWTError:
            raise ApiError(401, "invalid_credentials", "令牌格式无效") from None
        public_key = self.jwks.get(str(kid))
        if not public_key:
            raise ApiError(401, "invalid_credentials", "令牌签名密钥未知")
        try:
            claims = jwt.decode(
                token,
                public_key,
                algorithms=list(self.algorithms),
                leeway=self.leeway_seconds,
                audience=self.audience,
                issuer=self.issuer,
                options={
                    # exp 必填：PyJWT 只在 exp 存在时才校验它，缺 exp 的令牌永不过期
                    "require": ["exp"],
                    "verify_aud": True,
                    "verify_iss": True,
                },
            )
        except jwt.ExpiredSignatureError:
            raise ApiError(401, "token_expired", "令牌已过期") from None
        except jwt.PyJWTError:
            raise ApiError(401, "invalid_credentials", "令牌校验失败") from None

        raw_tenant = claims.get(self.tenant_claim)
        if not raw_tenant:
            raise ApiError(401, "invalid_credentials", "令牌缺少租户声明")
        tenant_id = self.tenant_map.get(str(raw_tenant), str(raw_tenant))
        subject = str(claims.get("sub") or tenant_id)
        return Identity(
            tenant_id=tenant_id, principal=f"jwt:{subject}", kind="jwt"
        )


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip() or None


def load_authenticator(path: Path | None) -> Authenticator:
    """没配认证文件就没有任何有效凭证——未认证默认拒绝，不放行。"""
    if path is None:
        return Authenticator()
    return Authenticator.from_file(path)
