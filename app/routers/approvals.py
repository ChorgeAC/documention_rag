import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.db import audit, get_conn
from app.deps import Principal, get_principal, require_admin

router = APIRouter(prefix="/approvals", tags=["approvals"])


class Decision(BaseModel):
    note: str | None = Field(default=None, max_length=500)


@router.get("")
def list_approvals(status: Literal["pending", "approved", "rejected"] | None = Query(None),
                   p: Principal = Depends(get_principal)):
    """Admins see every request in the tenant; regular users see only their own."""
    sql = ("SELECT id, request_type, payload, requested_by, status, decided_by, decision_note, "
           "created_at, decided_at FROM approvals WHERE tenant_id=%s")
    args: list = [p.tenant_id]
    if p.role != "admin":
        sql += " AND requested_by=%s"
        args.append(p.user_id)
    if status:
        sql += " AND status=%s"
        args.append(status)
    with get_conn() as conn:
        return conn.execute(sql + " ORDER BY created_at DESC LIMIT 200", args).fetchall()


def _decide(approval_id: uuid.UUID, new_status: str, body: Decision, p: Principal):
    with get_conn() as conn:
        # Single conditional UPDATE: two admins deciding at once can't both succeed.
        row = conn.execute(
            "UPDATE approvals SET status=%s, decided_by=%s, decision_note=%s, decided_at=now() "
            "WHERE id=%s AND tenant_id=%s AND status='pending' RETURNING id, request_type, status",
            (new_status, p.user_id, body.note, approval_id, p.tenant_id)).fetchone()
        if not row:
            exists = conn.execute("SELECT status FROM approvals WHERE id=%s AND tenant_id=%s",
                                  (approval_id, p.tenant_id)).fetchone()
            if not exists:
                raise HTTPException(404, "Approval not found")
            raise HTTPException(409, f"Already {exists['status']}")
        audit(conn, p.tenant_id, f"approval.{new_status}", p.user_id, "approval", str(approval_id),
              {"type": row["request_type"], "note": body.note})
    # Recording only: the requested action (delete / modify) is NOT executed here.
    return {"id": str(approval_id), "status": new_status, "executed": False}


@router.post("/{approval_id}/approve")
def approve(approval_id: uuid.UUID, body: Decision = Decision(), p: Principal = Depends(require_admin)):
    return _decide(approval_id, "approved", body, p)


@router.post("/{approval_id}/reject")
def reject(approval_id: uuid.UUID, body: Decision = Decision(), p: Principal = Depends(require_admin)):
    return _decide(approval_id, "rejected", body, p)
