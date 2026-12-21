import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agent import graph
from app.db import get_conn
from app.deps import Principal, get_principal

router = APIRouter(tags=["chat"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None


@router.post("/chat")
def chat(body: ChatIn, p: Principal = Depends(get_principal)):
    cid = str(body.conversation_id) if body.conversation_id else None
    if cid:
        with get_conn() as conn:
            ok = conn.execute("SELECT 1 FROM conversations WHERE id=%s AND tenant_id=%s AND user_id=%s",
                              (cid, p.tenant_id, p.user_id)).fetchone()
        if not ok:
            raise HTTPException(404, "Conversation not found")
    s = graph.run(p.tenant_id, p.user_id, body.message.strip(), cid)
    return {"conversation_id": s["conversation_id"], "message_id": s["message_id"], "answer": s["answer"],
            "sources": s.get("sources", []), "blocked": bool(s.get("blocked")),
            "approval_id": s.get("approval_id"), "timings_ms": s.get("timings", {})}


@router.get("/conversations")
def conversations(p: Principal = Depends(get_principal)):
    with get_conn() as conn:
        return conn.execute("SELECT id, title, updated_at FROM conversations WHERE tenant_id=%s AND user_id=%s "
                            "ORDER BY updated_at DESC LIMIT 50", (p.tenant_id, p.user_id)).fetchall()


@router.get("/conversations/{conv_id}")
def conversation(conv_id: uuid.UUID, p: Principal = Depends(get_principal)):
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM conversations WHERE id=%s AND tenant_id=%s AND user_id=%s",
                            (conv_id, p.tenant_id, p.user_id)).fetchone():
            raise HTTPException(404, "Conversation not found")
        return conn.execute("SELECT id, role, content, sources, blocked, created_at FROM messages "
                            "WHERE conversation_id=%s ORDER BY created_at", (conv_id,)).fetchall()
