"""Build eval/gold.json: which document pages contain the answer to each eval question.

    python scripts/label_gold.py [tenant_id]        # tenant defaults to 'futran'

For every answerable question it looks at the stored chunks (grouped by document + page) and marks the pages whose
text contains ALL of the question's must_include keywords. Those pages are the "gold" evidence that run_eval.py
uses to compute hit@5 and the rank of the first correct source. Read-only (one SELECT, no embedding calls).
Run it yourself, then SKIM eval/gold.json: keyword matching can include an extra page or miss one. Edit by hand
where needed; questions with an empty list are reported as "unlabeled" and excluded from the retrieval metrics.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from app import db  # noqa: E402
from run_eval import (COULDNT_FIND, EVAL_FILE, GOLD_FILE, NUMBER_WORDS, contains,  # noqa: E402
                      expected_file_hints)


def main() -> None:
    tenant = sys.argv[1] if len(sys.argv) > 1 else "futran"
    db.open_pool()
    try:
        with db.pool.connection() as conn:
            rows = conn.execute(
                "SELECT d.filename, c.page, c.chunk_idx, c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
                "WHERE c.tenant_id = %s AND d.status = 'ready' ORDER BY d.filename, c.page, c.chunk_idx",
                (tenant,),
            ).fetchall()
    finally:
        db.close_pool()

    pages: dict[tuple, list[str]] = defaultdict(list)
    for r in rows:
        pages[(r["filename"], r["page"])].append(r["text"])
    page_text = {k: "\n".join(v) for k, v in pages.items()}
    print(f"{len(rows)} chunks on {len(page_text)} pages")

    questions = json.loads(EVAL_FILE.read_text(encoding="utf-8"))["questions"]
    gold, unlabeled = {}, []
    for q in questions:
        if q["category"] in ("no_answer", "guardrail", "hitl"):
            continue
        kws = [k for k in q.get("must_include", []) if k.lower() not in COULDNT_FIND]
        # tiny numbers ("2", "five") match almost every page: use them only if nothing more specific exists
        strong = [k for k in kws if not (k.strip().isdigit() and len(k.strip()) <= 2) and k.lower() not in NUMBER_WORDS]
        kws = strong or kws
        if not kws:
            unlabeled.append(q["id"])
            continue
        # only look in the documents the question says it comes from (e.g. "Handbook 2.3", "WFH Policy 5.1")
        hints = expected_file_hints(q.get("source", ""))
        cand = {k: t for k, t in page_text.items() if not hints or any(h in k[0].lower() for h in hints)}

        def coverage(t: str) -> float:
            return sum(contains(t, k) for k in kws) / len(kws)

        full = [k for k, t in cand.items() if coverage(t) == 1.0]
        tag = ""
        if not full:  # e.g. an answer that spans two documents: keep the best partial page(s) of each document
            tag = " (partial match - check by hand)"
            for doc in sorted({k[0] for k in cand}):
                scored = [(coverage(t), k) for k, t in cand.items() if k[0] == doc]
                best = max(scored)[0] if scored else 0
                if best >= 0.5:
                    full += [k for c, k in scored if c == best]
        hit = [{"filename": f, "page": p} for f, p in full]
        gold[q["id"]] = hit
        if not hit:
            unlabeled.append(q["id"])
        elif len(hit) > 4:
            tag += " (many pages - keywords too generic, consider editing)"
        print(f"{q['id']:<4} {len(hit)} page(s) " + ", ".join(f"{h['filename'][:22]} p.{h['page']}" for h in hit[:6]) + tag)

    GOLD_FILE.write_text(json.dumps({"tenant": tenant, "gold": gold}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nWritten {GOLD_FILE}")
    print("Unlabeled (no page contained all keywords - fix by hand or ignore): " + (", ".join(unlabeled) or "none"))


if __name__ == "__main__":
    main()
