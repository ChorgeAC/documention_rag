"""Token verification tests using a locally generated RSA key (no AWS needed). Requires PyJWT[crypto]."""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from app import auth
from app.config import settings

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def cfg(monkeypatch):
    monkeypatch.setattr(settings, "cognito_user_pool_id", "ap-southeast-2_TEST")
    monkeypatch.setattr(settings, "cognito_client_id", "client123")
    monkeypatch.setattr(settings, "cognito_region", "ap-southeast-2")
    monkeypatch.setattr(auth, "_signing_key", lambda token: KEY.public_key())
    monkeypatch.setattr(auth, "tenant_active", lambda t: t in ("acme", "atlas-platform"))
    monkeypatch.setattr(auth, "user_active", lambda e: True)


def token(key=KEY, **over):
    claims = {"sub": "u1", "iss": auth.issuer(), "aud": "client123", "token_use": "id", "exp": int(time.time()) + 600,
              "email": "Alice@Acme.com", "email_verified": True, "custom:tenant_id": "acme", "cognito:groups": ["admin"]}
    claims.update(over)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256")


def test_valid_admin():
    p = auth.principal_from_claims(auth.verify_id_token(token()))
    assert (p.tenant_id, p.user_id, p.role) == ("acme", "alice@acme.com", "admin")


def test_member_role():
    assert auth.principal_from_claims(auth.verify_id_token(token(**{"cognito:groups": ["member"]}))).role == "user"


@pytest.mark.parametrize("bad", [
    {"exp": int(time.time()) - 10}, {"aud": "other"}, {"iss": "https://evil.example"}, {"token_use": "access"},
])
def test_rejected_tokens(bad):
    with pytest.raises(HTTPException) as e:
        auth.verify_id_token(token(**bad))
    assert e.value.status_code == 401


def test_wrong_signature():
    with pytest.raises(HTTPException) as e:
        auth.verify_id_token(token(key=OTHER))
    assert e.value.status_code == 401


@pytest.mark.parametrize("claims", [{"custom:tenant_id": None}, {"custom:tenant_id": "ghost"},
                                    {"custom:tenant_id": "../x"}, {"email_verified": False}])
def test_no_valid_workspace(claims):
    with pytest.raises(HTTPException) as e:
        auth.principal_from_claims(auth.verify_id_token(token(**claims)))
    assert e.value.status_code == 403
