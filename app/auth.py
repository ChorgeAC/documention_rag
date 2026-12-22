"""Amazon Cognito: ID-token verification and password login helpers."""
import re
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi import HTTPException

from app.config import settings

_TENANT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_jwks = None
_tenant_cache: dict[str, float] = {}   # tenant_id -> expiry (known-good tenants only)


def issuer() -> str:
    return f"https://cognito-idp.{settings.cognito_region}.amazonaws.com/{settings.cognito_user_pool_id}"


def validate_config() -> None:
    if settings.auth_mode != "cognito":
        return
    if not (settings.cognito_user_pool_id and settings.cognito_client_id):
        raise RuntimeError("AUTH_MODE=cognito needs COGNITO_USER_POOL_ID and COGNITO_CLIENT_ID")
    try:
        import jwt  # noqa: F401
        import cryptography  # noqa: F401
    except ImportError as e:
        raise RuntimeError('AUTH_MODE=cognito needs PyJWT: pip install "PyJWT[crypto]==2.10.1"') from e


def _signing_key(token: str):
    from jwt import PyJWKClient  # lazy: only needed in cognito mode
    global _jwks
    if _jwks is None:
        _jwks = PyJWKClient(issuer() + "/.well-known/jwks.json", cache_keys=True, lifespan=3600)
    return _jwks.get_signing_key_from_jwt(token).key


def verify_id_token(token: str) -> dict:
    """Return verified claims, or raise 401. Checks signature, expiry, issuer, audience and token_use."""
    import jwt  # lazy: only needed in cognito mode
    try:
        claims = jwt.decode(token, _signing_key(token), algorithms=["RS256"], audience=settings.cognito_client_id,
                            issuer=issuer(), options={"require": ["exp", "iss", "aud", "sub"]})
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"})
    if claims.get("token_use") != "id":
        raise HTTPException(401, "Send the ID token", headers={"WWW-Authenticate": "Bearer"})
    return claims


PLATFORM_TENANT = "atlas-platform"
_ok: dict[tuple, float] = {}   # positive lookups cached ~60 s: ("t", tenant) / ("u", email) -> expiry


def forget(*keys: tuple) -> None:
    for k in keys:
        _ok.pop(k, None)


def _cached(key: tuple, loader) -> bool:
    now = time.time()
    if _ok.get(key, 0) > now:
        return True
    ok = loader()
    if ok:
        _ok[key] = now + 60
    return ok


def tenant_active(tenant_id: str) -> bool:
    from app.db import get_conn

    def load():
        with get_conn() as conn:
            row = conn.execute("SELECT status FROM tenants WHERE id=%s", (tenant_id,)).fetchone()
        return bool(row) and row["status"] == "active"
    return _cached(("t", tenant_id), load)


def user_active(email: str) -> bool:
    """False only if the user was explicitly disabled (no row = fine; Cognito is the source of truth)."""
    from app.db import get_conn

    def load():
        with get_conn() as conn:
            row = conn.execute("SELECT status FROM users WHERE email=%s", (email,)).fetchone()
        return row is None or row["status"] != "disabled"
    return _cached(("u", email), load)


def role_from_groups(groups: list[str]) -> str:
    return "super_admin" if "super_admin" in groups else "admin" if "admin" in groups else "member"


def principal_from_claims(claims: dict):
    from app.deps import Principal
    tenant = claims.get("custom:tenant_id", "")
    email = (claims.get("email") or "").lower()
    if not _TENANT_RE.match(tenant) or not email or not claims.get("email_verified", False):
        raise HTTPException(403, "Account is not assigned to a workspace")
    role = role_from_groups(claims.get("cognito:groups", []))
    # The platform workspace holds the super admin and nobody else; customers never live there.
    if (role == "super_admin") != (tenant == PLATFORM_TENANT):
        raise HTTPException(403, "Account is not assigned to a valid workspace")
    if not tenant_active(tenant):
        raise HTTPException(403, "Workspace not found or suspended")
    if not user_active(email):
        raise HTTPException(403, "Account is disabled")
    return Principal(tenant_id=tenant, user_id=email, role=role)


# ---- password login (Cognito InitiateAuth; no AWS credentials needed for these calls) ----
def _idp():
    return boto3.client("cognito-idp", region_name=settings.cognito_region, config=Config(retries={"max_attempts": 2}))


def _tokens(res: dict) -> dict:
    return {"id_token": res["IdToken"], "refresh_token": res.get("RefreshToken"), "expires_in": res["ExpiresIn"]}


def _raise(e: ClientError):
    code = e.response["Error"]["Code"]
    if code in ("NotAuthorizedException", "UserNotFoundException"):
        raise HTTPException(401, "Incorrect email or password")
    if code in ("TooManyRequestsException", "LimitExceededException"):
        raise HTTPException(429, "Too many attempts. Try again later.")
    if code in ("InvalidPasswordException", "InvalidParameterException"):
        raise HTTPException(400, e.response["Error"]["Message"])
    if code == "ExpiredCodeException":
        raise HTTPException(400, "Session expired. Sign in again.")
    raise HTTPException(400, "Sign-in failed")


def login(email: str, password: str) -> dict:
    try:
        r = _idp().initiate_auth(AuthFlow="USER_PASSWORD_AUTH", ClientId=settings.cognito_client_id,
                                 AuthParameters={"USERNAME": email, "PASSWORD": password})
    except ClientError as e:
        _raise(e)
    if r.get("ChallengeName") == "NEW_PASSWORD_REQUIRED":
        return {"challenge": "NEW_PASSWORD_REQUIRED", "session": r["Session"]}
    if "AuthenticationResult" not in r:
        raise HTTPException(400, f"Unsupported sign-in step: {r.get('ChallengeName')}")
    return _tokens(r["AuthenticationResult"])


def set_new_password(email: str, new_password: str, session: str) -> dict:
    try:
        r = _idp().respond_to_auth_challenge(
            ChallengeName="NEW_PASSWORD_REQUIRED", ClientId=settings.cognito_client_id, Session=session,
            ChallengeResponses={"USERNAME": email, "NEW_PASSWORD": new_password})
    except ClientError as e:
        _raise(e)
    return _tokens(r["AuthenticationResult"])


def refresh(refresh_token: str) -> dict:
    try:
        r = _idp().initiate_auth(AuthFlow="REFRESH_TOKEN_AUTH", ClientId=settings.cognito_client_id,
                                 AuthParameters={"REFRESH_TOKEN": refresh_token})
    except ClientError:
        raise HTTPException(401, "Session expired. Sign in again.")
    return _tokens(r["AuthenticationResult"])
