"""Print the full text of every stored chunk on one page of a document (read-only, one SELECT, no AWS calls).

    python scripts/show_chunks.py "Handbook" 11 [tenant_id]

The first argument is a case-insensitive part of the filename; tenant_id defaults to 'futran'.
Use it to see where a fact sits relative to chunk boundaries when retrieval or an answer misses it.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    part, page = sys.argv[1], int(sys.argv[2])
    tenant = sys.argv[3] if len(sys.argv) > 3 else "futran"
    db.open_pool()
    try:
        with db.pool.connection() as conn:
            rows = conn.execute(
                "SELECT d.filename, c.chunk_idx, c.page, c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
                "WHERE c.tenant_id = %s AND d.status = 'ready' AND d.filename ILIKE %s AND c.page = %s "
                "ORDER BY d.filename, c.chunk_idx",
                (tenant, f"%{part}%", page),
            ).fetchall()
    finally:
        db.close_pool()
    if not rows:
        sys.exit("No chunks found for that filename part / page.")
    for r in rows:
        print(f"===== {r['filename']}  p.{r['page']}  chunk #{r['chunk_idx']}  ({len(r['text'])} chars)")
        print(r["text"])
        print()


if __name__ == "__main__":
    main()
