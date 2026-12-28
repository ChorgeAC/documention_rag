"""Show what retrieval sees for a question: top chunks with scores, BELOW the cutoff too.

    python scripts/debug_retrieval.py "How many casual leaves can I carry forward to next year?" [tenant_id] [top_n]

tenant_id defaults to 'futran'. Read-only (one embedding call + one SELECT). Run it yourself; it prints
document, page, chunk index, score and the first 160 characters of each chunk.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # project root, so "app" imports work

from app import bedrock, db, vectorstore  # noqa: E402
from app.config import settings


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    question = sys.argv[1]
    tenant = sys.argv[2] if len(sys.argv) > 2 else "futran"
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 15
    db.open_pool()
    try:
        vec = bedrock.embed(question)
        hits = vectorstore.query(tenant, vec, n)
        try:
            kw_hits = vectorstore.keyword_query(tenant, question, vec, n)
        except Exception as e:  # migration 004 not applied yet
            kw_hits, kw_err = [], str(e).splitlines()[0]
        else:
            kw_err = None
    finally:
        db.close_pool()
    print(f"min_score={settings.retrieval_min_score}  top_k={settings.retrieval_top_k}  tenant={tenant}\n")
    for i, h in enumerate(hits, 1):
        mark = "  " if h["score"] >= settings.retrieval_min_score else "x "
        text = " ".join(h["text"].split())[:160]
        print(f"{mark}{i:>2}. {h['score']:.3f}  {h['filename'][:34]:<34} p.{h['page']} #{h['chunk_idx']}  {text}")
    print("\nx = below the cutoff (not sent to the model)")

    print(f"\nKEYWORD matches (full-text; a chunk with cosine >= {settings.retrieval_kw_min_score} is kept even "
          f"below the cutoff):")
    if kw_err:
        print(f"  keyword search unavailable: {kw_err}\n  (run  python scripts/migrate.py  to add migration 004)")
    for i, h in enumerate(kw_hits, 1):
        text = " ".join(h["text"].split())[:140]
        print(f"   {i:>2}. kw={h['kw_score']:.3f} cos={h['score']:.3f}  {h['filename'][:30]:<30} "
              f"p.{h['page']} #{h['chunk_idx']}  {text}")


if __name__ == "__main__":
    main()
