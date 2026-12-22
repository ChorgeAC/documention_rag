"""Super-admin only: onboard organizations. Never exposes a customer's documents or conversations."""
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import auth, cognito_admin
from app.db import audit, get_conn
from app.deps import Principal, require_super_admin

router = APIRouter(prefix="/platform", tags=["platform"])
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class OrgIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    admin_email: str = Field(pattern=EMAIL, max_length=254)


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50]
    return s if len(s) >= 2 else "org"


@router.post("/tenants", status_code=201)
def create_org(body: OrgIn, p: Principal = Depends(require_super_admin)):
    """Create an organization and invite its first admin."""
    email = body.admin_email.strip().lower()
    with get_conn() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email=%s", (email,)).fetchone():
            raise HTTPException(409, "A user with this email already exists")
        tid = base = _slug(body.name)
        while tid == auth.PLATFORM_TENANT or conn.execute("SELECT 1 FROM tenants WHERE id=%s", (tid,)).fetchone():
            tid = f"{base}-{secrets.token_hex(2)}"
        conn.execute("INSERT INTO tenants (id, name) VALUES (%s,%s)", (tid, body.name.strip()))
    try:
        shown = cognito_admin.invite(email, tid, "admin")
    except Exception:
        with get_conn() as conn:                      # roll back the half-created organization
            conn.execute("DELETE FROM tenants WHERE id=%s", (tid,))
        raise
    with get_conn() as conn:
        conn.execute("INSERT INTO users (tenant_id, email, role, invited_by) VALUES (%s,%s,'admin',%s)",
                     (tid, email, p.user_id))
        audit(conn, auth.PLATFORM_TENANT, "tenant.created", p.user_id, "tenant", tid, {"admin": email})
    return {"tenant_id": tid, "name": body.name.strip(), "admin_email": email, "temporary_password": shown}


@router.get("/tenants")
def list_orgs(p: Principal = Depends(require_super_admin)):
    """Organizations with usage COUNTS only (no content)."""
    with get_conn() as conn:
        return conn.execute(
            "SELECT t.id, t.name, t.status, t.created_at, "
            " (SELECT count(*) FROM users u WHERE u.tenant_id=t.id AND u.status<>'disabled') AS users, "
            " (SELECT count(*) FROM documents d WHERE d.tenant_id=t.id AND d.status<>'deleted') AS documents, "
            " (SELECT count(*) FROM audit_events a WHERE a.tenant_id=t.id AND a.event_type='chat.answered' "
            "    AND a.created_at > now() - interval '30 days') AS answers_30d "
            "FROM tenants t WHERE t.id <> %s ORDER BY t.created_at DESC", (auth.PLATFORM_TENANT,)).fetchall()


def _set_status(tenant_id: str, status: str, p: Principal):
    with get_conn() as conn:
        row = conn.execute("UPDATE tenants SET status=%s WHERE id=%s AND id<>%s RETURNING id",
                           (status, tenant_id, auth.PLATFORM_TENANT)).fetchone()
        if not row:
            raise HTTPException(404, "Organization not found")
        audit(conn, auth.PLATFORM_TENANT, f"tenant.{status}", p.user_id, "tenant", tenant_id)
    auth.forget(("t", tenant_id))
    return {"tenant_id": tenant_id, "status": status}


@router.post("/tenants/{tenant_id}/suspend")
def suspend(tenant_id: str, p: Principal = Depends(require_super_admin)):
    return _set_status(tenant_id, "suspended", p)


@router.post("/tenants/{tenant_id}/activate")
def activate(tenant_id: str, p: Principal = Depends(require_super_admin)):
    return _set_status(tenant_id, "active", p)
