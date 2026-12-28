from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import auth
from app.config import settings
from app.deps import Principal, get_principal

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class NewPasswordIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    new_password: str = Field(min_length=8, max_length=256)
    session: str = Field(min_length=10, max_length=4096)


class ForgotIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class ResetIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=4, max_length=12)
    new_password: str = Field(min_length=8, max_length=256)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=4096)


def _need_cognito():
    if settings.auth_mode != "cognito":
        raise HTTPException(404, "Login is not enabled (AUTH_MODE=dev)")


@router.get("/config")
def config():
    return {"mode": settings.auth_mode}


@router.post("/login")
def login(body: LoginIn):
    _need_cognito()
    return auth.login(body.email.strip().lower(), body.password)


@router.post("/new-password")
def new_password(body: NewPasswordIn):
    """Completes the first-login step for users created by an admin with a temporary password."""
    _need_cognito()
    return auth.set_new_password(body.email.strip().lower(), body.new_password, body.session)


@router.post("/forgot-password")
def forgot_password(body: ForgotIn):
    """Emails a reset code. Same response whether or not the account exists (no user enumeration)."""
    _need_cognito()
    auth.forgot_password(body.email.strip().lower())
    return {"message": "If an account exists for that email, a verification code has been sent."}


@router.post("/reset-password")
def reset_password(body: ResetIn):
    _need_cognito()
    return auth.reset_password(body.email.strip().lower(), body.code.strip(), body.new_password)


@router.post("/refresh")
def refresh(body: RefreshIn):
    _need_cognito()
    return auth.refresh(body.refresh_token)


@router.get("/me")
def me(p: Principal = Depends(get_principal)):
    if settings.auth_mode == "cognito":
        from app.db import get_conn
        with get_conn() as conn:
            conn.execute("UPDATE users SET status='active' WHERE email=%s AND status='invited'", (p.user_id,))
    return {"user_id": p.user_id, "tenant_id": p.tenant_id, "role": p.role, "mode": settings.auth_mode}
