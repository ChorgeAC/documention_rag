import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.db import audit, get_conn
from app.deps import Principal, get_principal

router = APIRouter(tags=["feedback"])


class FeedbackIn(BaseModel):
    message_id: uuid.UUID
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/feedback", status_code=201)
def submit_feedback(body: FeedbackIn, p: Principal = Depends(get_principal)):
    """Thumbs up (1) / down (-1) on an assistant answer. One rating per user per message (re-rating replaces)."""
    with get_conn() as conn:
        ok = conn.execute(
            "SELECT 1 FROM messages m JOIN conversations c ON c.id=m.conversation_id "
            "WHERE m.id=%s AND m.role='assistant' AND c.tenant_id=%s AND c.user_id=%s",
            (body.message_id, p.tenant_id, p.user_id)).fetchone()
        if not ok:
            raise HTTPException(404, "Message not found")
        conn.execute("DELETE FROM feedback WHERE message_id=%s AND user_id=%s", (body.message_id, p.user_id))
        fid = conn.execute(
            "INSERT INTO feedback (tenant_id, message_id, user_id, rating, comment) VALUES (%s,%s,%s,%s,%s) "
            "RETURNING id", (p.tenant_id, body.message_id, p.user_id, body.rating, body.comment)).fetchone()["id"]
        audit(conn, p.tenant_id, "feedback.submitted", p.user_id, "message", str(body.message_id),
              {"rating": body.rating})
    return {"id": str(fid), "rating": body.rating}
