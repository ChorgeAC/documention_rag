"""Organization admin: manage members of their own organization only (tenant comes from the token)."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import auth, cognito_admin
from app.db import audit, get_conn
from app.deps import Principal, require_admin
from app.routers.platform import EMAIL

router = APIRouter(prefix="/team", tags=["team"])


class InviteIn(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=254)


@router.get("")
def list_team(p: Principal = Depends(require_admin)):
    with get_conn() as conn:
        return conn.execute("SELECT email, role, status, invited_by, created_at FROM users WHERE tenant_id=%s "
                            "ORDER BY role, email LIMIT 1000", (p.tenant_id,)).fetchall()


@router.post("/invite", status_code=201)
def invite(body: InviteIn, p: Principal = Depends(require_admin)):
    """Invite a MEMBER into the caller's organization. Role and tenant are fixed by the server."""
    email = body.email.strip().lower()
    with get_conn() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email=%s", (email,)).fetchone():
            raise HTTPException(409, "A user with this email already exists")
    shown = cognito_admin.invite(email, p.tenant_id, "member")
    with get_conn() as conn:
        conn.execute("INSERT INTO users (tenant_id, email, role, invited_by) VALUES (%s,%s,'member',%s)",
                     (p.tenant_id, email, p.user_id))
        audit(conn, p.tenant_id, "user.invited", p.user_id, "user", email, {"role": "member"})
    return {"email": email, "role": "member", "temporary_password": shown}


def _set_member(email: str, status: str, p: Principal):
    email = email.strip().lower()
    with get_conn() as conn:
        row = conn.execute("UPDATE users SET status=%s WHERE email=%s AND tenant_id=%s AND role='member' "
                           "RETURNING email", (status, email, p.tenant_id)).fetchone()
        if not row:
            exists = conn.execute("SELECT role FROM users WHERE email=%s AND tenant_id=%s", (email, p.tenant_id)).fetchone()
            if exists:
                raise HTTPException(400, "Only members can be changed here")
            raise HTTPException(404, "User not found")
        audit(conn, p.tenant_id, f"user.{status}", p.user_id, "user", email)
    cognito_admin.set_enabled(email, status != "disabled")
    auth.forget(("u", email))
    return {"email": email, "status": status}


@router.post("/{email}/disable")
def disable(email: str, p: Principal = Depends(require_admin)):
    return _set_member(email, "disabled", p)


@router.post("/{email}/enable")
def enable(email: str, p: Principal = Depends(require_admin)):
    return _set_member(email, "active", p)
