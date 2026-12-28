"""Vector storage on Postgres + pgvector (table: chunks). Cosine distance, tenant-filtered."""
import re

from psycopg.types.json import Jsonb  # noqa: F401

from app.db import get_conn


def _vec(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


def replace_document(tenant_id: str, document_id, chunks: list[dict]) -> None:
    """Atomically swap all chunks of a document. chunks: [{chunk_idx, page, text, embedding}]."""
    with get_conn() as conn:
        conn.execute("DELETE FROM chunks WHERE document_id=%s", (document_id,))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO chunks (document_id, tenant_id, chunk_idx, page, text, embedding) "
                "VALUES (%s,%s,%s,%s,%s,%s::vector)",
                [(document_id, tenant_id, c["chunk_idx"], c["page"], c["text"], _vec(c["embedding"]))
                 for c in chunks],
            )


# Table-of-contents pages ("Travel ........ 15") match every question vaguely and crowd out real content.
# A run of 10+ dots is a reliable marker, so such chunks are skipped at query time.
_NOT_TOC = r"c.text !~ '\.{10,}'"
_WORD = re.compile(r"[A-Za-z0-9]{2,}")


def query(tenant_id: str, vector: list[float], top_k: int = 5) -> list[dict]:
    """Nearest chunks for this tenant (only from 'ready' documents). score = cosine similarity."""
    with get_conn() as conn:
        return conn.execute(
            "SELECT c.document_id::text AS doc_id, d.filename, c.chunk_idx, c.page, c.text, "
            "       1 - (c.embedding <=> %s::vector) AS score "
            "FROM chunks c JOIN documents d ON d.id = c.document_id "
            f"WHERE c.tenant_id=%s AND d.status='ready' AND {_NOT_TOC} "
            "ORDER BY c.embedding <=> %s::vector LIMIT %s",
            (_vec(vector), tenant_id, _vec(vector), top_k),
        ).fetchall()


def keyword_query(tenant_id: str, text: str, vector: list[float], top_k: int = 20) -> list[dict]:
    """Chunks containing ANY of the question's words (Postgres full-text, English stemming), best match first.
    `vector` is only used to also report each chunk's cosine score, so both searches return the same shape.
    Needs migration 004 (tsv column)."""
    terms = list(dict.fromkeys(w.lower() for w in _WORD.findall(text)))
    if not terms:
        return []
    with get_conn() as conn:
        return conn.execute(
            "SELECT c.document_id::text AS doc_id, d.filename, c.chunk_idx, c.page, c.text, "
            "       1 - (c.embedding <=> %s::vector) AS score, ts_rank_cd(c.tsv, q.query) AS kw_score "
            "FROM chunks c JOIN documents d ON d.id = c.document_id "
            "CROSS JOIN to_tsquery('english', %s) AS q(query) "
            f"WHERE c.tenant_id=%s AND d.status='ready' AND c.tsv @@ q.query AND {_NOT_TOC} "
            "ORDER BY kw_score DESC LIMIT %s",
            (_vec(vector), " | ".join(terms), tenant_id, top_k),
        ).fetchall()
