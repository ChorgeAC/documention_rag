"""Vector storage on Postgres + pgvector (table: chunks). Cosine distance, tenant-filtered."""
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


def query(tenant_id: str, vector: list[float], top_k: int = 5) -> list[dict]:
    """Nearest chunks for this tenant (only from 'ready' documents). score = cosine similarity."""
    with get_conn() as conn:
        return conn.execute(
            "SELECT c.document_id::text AS doc_id, d.filename, c.chunk_idx, c.page, c.text, "
            "       1 - (c.embedding <=> %s::vector) AS score "
            "FROM chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE c.tenant_id=%s AND d.status='ready' "
            "ORDER BY c.embedding <=> %s::vector LIMIT %s",
            (_vec(vector), tenant_id, _vec(vector), top_k),
        ).fetchall()
