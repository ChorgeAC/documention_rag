from fastapi import APIRouter, Depends, Query

from app.db import get_conn
from app.deps import Principal, require_admin

router = APIRouter(tags=["metrics"])


@router.get("/metrics")
def metrics(days: int = Query(7, ge=1, le=90), p: Principal = Depends(require_admin)):
    """Tenant-wide counts and chat latency (from audit events) for the last N days."""
    t = p.tenant_id
    with get_conn() as conn:
        docs = conn.execute("SELECT status, count(*) n FROM documents WHERE tenant_id=%s GROUP BY status", (t,)).fetchall()
        events = conn.execute(
            "SELECT event_type, count(*) n FROM audit_events WHERE tenant_id=%s AND event_type LIKE 'chat.%%' "
            "AND created_at > now() - make_interval(days => %s) GROUP BY event_type", (t, days)).fetchall()
        lat = conn.execute(
            "SELECT count(*) n, avg((details->>'latency_ms')::int) avg_ms, "
            "percentile_cont(0.5) WITHIN GROUP (ORDER BY (details->>'latency_ms')::int) p50_ms, "
            "percentile_cont(0.95) WITHIN GROUP (ORDER BY (details->>'latency_ms')::int) p95_ms "
            "FROM audit_events WHERE tenant_id=%s AND event_type='chat.answered' "
            "AND created_at > now() - make_interval(days => %s)", (t, days)).fetchone()
        approvals = conn.execute("SELECT status, count(*) n FROM approvals WHERE tenant_id=%s GROUP BY status", (t,)).fetchall()
        fb = conn.execute("SELECT rating, count(*) n FROM feedback WHERE tenant_id=%s "
                          "AND created_at > now() - make_interval(days => %s) GROUP BY rating", (t, days)).fetchall()
        failures = conn.execute(
            "SELECT count(*) n FROM audit_events WHERE tenant_id=%s AND event_type='ingest.failed' "
            "AND created_at > now() - make_interval(days => %s)", (t, days)).fetchone()["n"]
    r = lambda v: None if v is None else round(float(v))  # noqa: E731
    return {
        "window_days": days,
        "documents": {d["status"]: d["n"] for d in docs},
        "chat_events": {e["event_type"].removeprefix("chat."): e["n"] for e in events},
        "answer_latency_ms": {"count": lat["n"], "avg": r(lat["avg_ms"]), "p50": r(lat["p50_ms"]), "p95": r(lat["p95_ms"])},
        "approvals": {a["status"]: a["n"] for a in approvals},
        "feedback": {"up": next((f["n"] for f in fb if f["rating"] == 1), 0),
                     "down": next((f["n"] for f in fb if f["rating"] == -1), 0)},
        "ingest_failures": failures,
    }
