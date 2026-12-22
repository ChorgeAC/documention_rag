from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException

from app.config import settings


@dataclass
class Principal:
    tenant_id: str
    user_id: str
    role: str  # "member" | "admin" | "super_admin"


def get_principal(
    authorization: str | None = Header(default=None),
    x_tenant_id: str = Header(default="default"),
    x_user_id: str = Header(default="anonymous"),
    x_role: str = Header(default="user"),
) -> Principal:
    """Who is calling.

    AUTH_MODE=cognito: tenant, user and role come ONLY from a verified Cognito ID token (X-* headers are ignored).
    AUTH_MODE=dev: identity comes from X-* headers. INSECURE - local development only.
    """
    if settings.auth_mode == "cognito":
        from app import auth
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
        return auth.principal_from_claims(auth.verify_id_token(token))
    return Principal(x_tenant_id, x_user_id, x_role if x_role in ("admin", "super_admin") else "member")


def require_admin(p: Principal = Depends(get_principal)) -> Principal:
    if p.role != "admin":
        raise HTTPException(403, "Administrator role required")
    return p


def require_super_admin(p: Principal = Depends(get_principal)) -> Principal:
    if p.role != "super_admin":
        raise HTTPException(403, "Platform administrator role required")
    return p
