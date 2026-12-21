from dataclasses import dataclass

from fastapi import Header


@dataclass
class Principal:
    tenant_id: str
    user_id: str
    role: str  # "user" | "admin"


def get_principal(
    x_tenant_id: str = Header(default="default"),
    x_user_id: str = Header(default="anonymous"),
    x_role: str = Header(default="user"),
) -> Principal:
    """DEMO identity from headers. Replace with real auth (e.g. Cognito/JWT) before production."""
    return Principal(x_tenant_id, x_user_id, "admin" if x_role == "admin" else "user")


from fastapi import Depends, HTTPException  # noqa: E402


def require_admin(p: Principal = Depends(get_principal)) -> Principal:
    if p.role != "admin":
        raise HTTPException(403, "Administrator role required")
    return p
