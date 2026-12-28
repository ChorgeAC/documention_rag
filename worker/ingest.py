"""Ingestion worker: S3 -> extract -> chunk -> Titan embeddings -> Postgres (pgvector), tracking status in Postgres.

Run from D:\\RAG:
    python -m worker.ingest            # poll forever
    python -m worker.ingest --once     # process everything pending, then exit
    python -m worker.ingest --doc <id> # (re)process one document
    python -m worker.ingest --doc <id> --only-uploaded   # same, but only if still 'uploaded' (used by the API launcher)
"""
import argparse
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor


from app import bedrock, db, s3, vectorstore
from app.config import settings
from worker.extract import build_chunks

log = logging.getLogger("ingest")
STALE_MINUTES = 15
POLL_SECONDS = 5


def claim_next(doc_id: str | None = None, reprocess: bool = True):
    """Atomically take one 'uploaded' document (SKIP LOCKED lets several workers run safely).
    With doc_id, `reprocess=False` takes it only if still 'uploaded' (used for tasks launched by the API,
    so a late or duplicate launch can't redo a finished document); `reprocess=True` also re-takes ready/failed."""
    statuses = ["uploaded", "ready", "failed"] if reprocess else ["uploaded"]
    with db.get_conn() as conn:
        if doc_id:
            row = conn.execute(
                "UPDATE documents SET status='processing', error=NULL, updated_at=now() "
                "WHERE id=%s AND status = ANY(%s) RETURNING *", (doc_id, statuses)).fetchone()
        else:
            row = conn.execute(
                "UPDATE documents SET status='processing', error=NULL, updated_at=now() WHERE id = ("
                "  SELECT id FROM documents WHERE status='uploaded' "
                "  ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *").fetchone()
        return row


def recover_stale() -> None:
    """A worker that crashed mid-document leaves it 'processing'; put it back in the queue."""
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE documents SET status='uploaded', updated_at=now() "
            "WHERE status='processing' AND updated_at < now() - make_interval(mins => %s)", (STALE_MINUTES,))


def process(doc: dict) -> None:
    doc_id, tenant = str(doc["id"]), doc["tenant_id"]
    t0 = time.time()
    try:
        obj = s3.client().get_object(Bucket=settings.s3_bucket, Key=doc["s3_key"])
        data = obj["Body"].read()
        chunks = build_chunks(doc["filename"], data)
        if not chunks:
            raise ValueError("No extractable text (scanned/image-only document?)")

        with ThreadPoolExecutor(max_workers=4) as pool:
            vectors_values = list(pool.map(lambda c: bedrock.embed(c["text"]), chunks))

        rows = [{"chunk_idx": i, "page": c["page"], "text": c["text"], "embedding": v}
                for i, (c, v) in enumerate(zip(chunks, vectors_values))]
        vectorstore.replace_document(tenant, doc["id"], rows)  # swaps old chunks atomically

        with db.get_conn() as conn:
            conn.execute("UPDATE documents SET status='ready', chunk_count=%s, error=NULL, updated_at=now() "
                         "WHERE id=%s", (len(chunks), doc["id"]))
            db.audit(conn, tenant, "ingest.completed", "worker", "document", doc_id,
                     {"chunks": len(chunks), "ms": int((time.time() - t0) * 1000)})
        log.info("ready  %s (%s) chunks=%d %.1fs", doc["filename"], doc_id, len(chunks), time.time() - t0)
    except Exception as e:  # noqa: BLE001 - any failure must be recorded, not crash the worker
        log.exception("failed %s (%s)", doc["filename"], doc_id)
        with db.get_conn() as conn:
            conn.execute("UPDATE documents SET status='failed', error=%s, updated_at=now() WHERE id=%s",
                         (str(e)[:500], doc["id"]))
            db.audit(conn, tenant, "ingest.failed", "worker", "document", doc_id, {"error": str(e)[:500]})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--doc")
    ap.add_argument("--only-uploaded", action="store_true",
                    help="with --doc: skip (exit 0) unless the document is still 'uploaded'")
    ap.add_argument("--reprocess-all", action="store_true",
                    help="re-chunk and re-embed every ready/failed document (after a chunking change), then exit")
    ap.add_argument("--tenant", help="with --reprocess-all: only this tenant")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db.open_pool()
    try:
        if args.reprocess_all:
            # Documents are not searchable while 'processing'; each is swapped atomically when done.
            with db.get_conn() as conn:
                n = conn.execute(
                    "UPDATE documents SET status='uploaded', updated_at=now() "
                    "WHERE status IN ('ready','failed') AND (%s::text IS NULL OR tenant_id=%s)",
                    (args.tenant, args.tenant)).rowcount
            log.info("queued %d document(s) for reprocessing", n)
            args.once = True
        if args.doc:
            doc = claim_next(args.doc, reprocess=not args.only_uploaded)
            if not doc:
                if args.only_uploaded:
                    log.info("skip %s (not in 'uploaded' state: already handled)", args.doc)
                    return
                sys.exit("Document not found or currently processing")
            process(doc)
            return
        log.info("worker started (%s)", "once" if args.once else "polling")
        while True:
            recover_stale()
            doc = claim_next()
            if doc:
                process(doc)
                continue
            if args.once:
                break
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        log.info("stopping")
    finally:
        db.close_pool()


if __name__ == "__main__":
    main()
