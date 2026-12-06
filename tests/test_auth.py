"""认证契约（ADR-007）。

锁定三件不能退化的事：JWT 必须带 `exp`、必须验 `iss` 与 `aud`、配了 JWKS
就必须配签发方与受众（否则服务启动即失败）。
"""

from __future__ import annotations

import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from pumice.auth import Authenticator
from pumice.errors import ApiError

KID = "key-2026-01"
ISSUER = "https://idp.example.com/"
AUDIENCE = "pumice"


@pytest.fixture(scope="module")
def key_pair():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    return private, pem


@pytest.fixture
def authenticator(key_pair):
    _, pem = key_pair
    return Authenticator(
        jwks={KID: pem},
        tenant_claim="tenant_id",
        audience=AUDIENCE,
        issuer=ISSUER,
    )


def _token(private, **overrides) -> str:
    payload = {
        "tenant_id": "tenant-a",
        "sub": "user-1",
        "aud": AUDIENCE,
        "iss": ISSUER,
        "exp": int(time.time()) + 300,
    }
    payload.update(overrides)
    return jwt.encode(payload, private, algorithm="RS256", headers={"kid": KID})


def test_valid_jwt_derives_tenant_from_claim(authenticator, key_pair):
    private, _ = key_pair

    identity = authenticator.authenticate(None, f"Bearer {_token(private)}")

    assert identity.tenant_id == "tenant-a"
    assert identity.principal == "jwt:user-1"
    assert identity.kind == "jwt"


def test_jwt_without_exp_is_rejected(authenticator, key_pair):
    private, _ = key_pair
    token = jwt.encode(
        {"tenant_id": "tenant-a", "aud": AUDIENCE, "iss": ISSUER},
        private,
        algorithm="RS256",
        headers={"kid": KID},
    )

    with pytest.raises(ApiError) as exc:
        authenticator.authenticate(None, f"Bearer {token}")

    assert exc.value.status_code == 401


def test_jwt_with_wrong_issuer_is_rejected(authenticator, key_pair):
    private, _ = key_pair

    with pytest.raises(ApiError) as exc:
        authenticator.authenticate(None, f"Bearer {_token(private, iss='https://evil/')}")

    assert exc.value.status_code == 401


def test_jwt_with_wrong_audience_is_rejected(authenticator, key_pair):
    private, _ = key_pair

    with pytest.raises(ApiError) as exc:
        authenticator.authenticate(None, f"Bearer {_token(private, aud='other')}")

    assert exc.value.status_code == 401


def test_expired_jwt_has_its_own_error_code(authenticator, key_pair):
    private, _ = key_pair

    with pytest.raises(ApiError) as exc:
        authenticator.authenticate(
            None, f"Bearer {_token(private, exp=int(time.time()) - 3600)}"
        )

    assert exc.value.status_code == 401
    assert exc.value.code == "token_expired"


def test_jwks_without_issuer_or_audience_fails_at_construction(key_pair):
    _, pem = key_pair

    with pytest.raises(ValueError):
        Authenticator(jwks={KID: pem}, audience=AUDIENCE)
    with pytest.raises(ValueError):
        Authenticator(jwks={KID: pem}, issuer=ISSUER)


def test_auth_file_with_jwks_but_no_issuer_fails_fast(tmp_path, key_pair):
    _, pem = key_pair
    path = tmp_path / "auth.json"
    path.write_text(
        json.dumps(
            {
                "jwks": {KID: {"public_key_pem": pem}},
                "jwt": {"audience": AUDIENCE, "issuer": None},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError):
        Authenticator.from_file(path)


def test_multiple_issuers_and_audiences_are_allowed(key_pair):
    private, pem = key_pair
    authenticator = Authenticator(
        jwks={KID: pem},
        audience=["pumice", "pumice-internal"],
        issuer=[ISSUER, "https://backup-idp.example.com/"],
    )

    identity = authenticator.authenticate(
        None, f"Bearer {_token(private, aud='pumice-internal')}"
    )

    assert identity.tenant_id == "tenant-a"


def test_api_key_authenticates_to_its_tenant():
    authenticator = Authenticator(api_keys={"key-a": ("tenant-a", "ci")})

    identity = authenticator.authenticate("key-a", None)

    assert identity.tenant_id == "tenant-a"
    assert identity.principal == "apikey:ci"


def test_tenant_map_rewrites_external_tenant_id(key_pair):
    _, pem = key_pair
    authenticator = Authenticator(
        jwks={KID: pem},
        tenant_map={"external-org-a": "tenant-a"},
        audience=AUDIENCE,
        issuer=ISSUER,
    )

    identity = authenticator.authenticate(
        None, f"Bearer {_token(key_pair[0], tenant_id='external-org-a')}"
    )

    assert identity.tenant_id == "tenant-a"
