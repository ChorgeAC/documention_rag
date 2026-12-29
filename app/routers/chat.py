import json
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent import graph
from app.db import get_conn
from app.deps import Principal, get_principal

router = APIRouter(tags=["chat"])
log = logging.getLogger("chat")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None


def _own_conversation_id(body: ChatIn, p: Principal) -> str | None:
    """The conversation id, after checking it belongs to this tenant and user (404 otherwise)."""
    cid = str(body.conversation_id) if body.conversation_id else None
    if cid:
        with get_conn() as conn:
            ok = conn.execute("SELECT 1 FROM conversations WHERE id=%s AND tenant_id=%s AND user_id=%s",
                              (cid, p.tenant_id, p.user_id)).fetchone()
        if not ok:
            raise HTTPException(404, "Conversation not found")
    return cid


@router.post("/chat")
def chat(body: ChatIn, p: Principal = Depends(get_principal)):
    cid = _own_conversation_id(body, p)
    return graph.public_result(graph.run(p.tenant_id, p.user_id, body.message.strip(), cid))


@router.post("/chat/stream")
def chat_stream(body: ChatIn, p: Principal = Depends(get_principal)):
    """Same workflow as POST /chat, but the answer is sent while it is being written.

    The response is NDJSON (one JSON object per line):
      {"type":"sources","sources":[...]}   once, right after retrieval (before any text)
      {"type":"delta","text":"..."}        many, the answer in pieces
      {"type":"done", ...}                 last: the final answer, sources, ids (same fields as POST /chat);
                                           the client should show this answer, since it can differ from the
                                           streamed text (refusal wording, output guardrail)
      {"type":"error","message":"..."}     instead of "done" if the run failed
    """
    cid = _own_conversation_id(body, p)   # validated before streaming starts, so a bad id is a normal 404
    question = body.message.strip()

    def lines():
        try:
            for event in graph.stream(p.tenant_id, p.user_id, question, cid):
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except Exception:  # noqa: BLE001 - the status line is already sent; report the failure in-band
            log.exception("chat stream failed")
            yield json.dumps({"type": "error", "message": "Something went wrong. Please try again."}) + "\n"

    # no-cache / no-buffering so proxies (ALB, nginx) pass the pieces through immediately
    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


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
