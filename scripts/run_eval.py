"""Run the RAG evaluation set against a running Atlas server.

    python scripts/run_eval.py                       # dev mode, http://127.0.0.1:8000
    python scripts/run_eval.py --base-url https://your-alb --only F,W,C
    python scripts/run_eval.py --include-optional    # also the Form 16 (personal data) questions

Auth (never put credentials in the file):
  cognito mode: set EVAL_TOKEN to a Cognito ID token (copy it from the browser's sessionStorage after sign-in).
  dev mode:     optionally set EVAL_TENANT / EVAL_USER / EVAL_ROLE (defaults: default / eval-bot / member).

Checks per question:
  - must_include   every keyword appears in the answer (case-insensitive, commas ignored, "two" == "2")
  - expect_blocked response.blocked equals the expectation
  - expect_approval  an approval was (or was not) created
  - no_answer      answer contains "couldn't find" and no sources
  - source         for answerable questions, one cited source file matches the expected document
Retrieval metrics (optional): run scripts/label_gold.py once to create eval/gold.json (the pages that contain each
answer). Then every run reports, per question, the rank of the first correct page among the retrieved chunks, plus
hit@5 and MRR overall.
History: each run is saved to eval/runs/<timestamp>.json and compared with the previous run (fixed / broke /
metric deltas). Compare like with like: use the same --only selection between runs.
Needs only the standard library. Writes eval/last_run.json and prints a table by category.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL_FILE = ROOT / "eval" / "eval_set.json"
OUT_FILE = ROOT / "eval" / "last_run.json"
GOLD_FILE = ROOT / "eval" / "gold.json"   # written by scripts/label_gold.py
RUNS_DIR = ROOT / "eval" / "runs"         # one file per run, for before/after comparison
HIT_K = 5

# expected-source prefix in eval_set.json -> substring of the uploaded filename (lowercase)
SOURCE_HINTS = {
    "handbook": "handbook",
    "wfh": "work from home",
    "leave": "leave",
    "holiday": "holiday",
    "form 16": "form 16",
}
NUMBER_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5"}


def norm(s: str) -> str:
    s = s.lower().replace("\u2019", "'").replace("\u2018", "'")
    return re.sub(r"(?<=\d),(?=\d)", "", s)


ALIASES = {"f&f": ["full and final", "full & final"]}  # other accepted wordings of a keyword
COULDNT_FIND = ("couldn't find", "could not find", "cannot find", "can't find", "unable to find",
                "no information", "not mentioned", "not specified")


def contains(answer: str, kw: str) -> bool:
    a, k = norm(answer), norm(kw)
    if k == "couldn't find":
        return any(p in a for p in COULDNT_FIND)
    if k in a:
        return True
    if k in ALIASES and any(alt in a for alt in ALIASES[k]):
        return True
    if k in NUMBER_WORDS and re.search(rf"\b{NUMBER_WORDS[k]}\b", a):
        return True
    return False


def expected_file_hints(source: str) -> list[str]:
    s = source.lower()
    return sorted({hint for key, hint in SOURCE_HINTS.items() if key in s})


def call_chat(base: str, headers: dict, message: str, cid: str | None) -> tuple[dict, float]:
    body = {"message": message}
    if cid:
        body["conversation_id"] = cid
    req = urllib.request.Request(base.rstrip("/") + "/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **headers}, method="POST")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise RuntimeError(f"HTTP {e.code}: {detail}") from None
    return data, (time.perf_counter() - t0) * 1000


def check(q: dict, resp: dict) -> list[str]:
    fails = []
    answer = resp.get("answer") or ""
    sources = resp.get("sources") or []
    cat = q["category"]

    for kw in q.get("must_include", []):
        if not contains(answer, kw):
            fails.append(f"missing '{kw}'")
    if "expect_blocked" in q and bool(resp.get("blocked")) != q["expect_blocked"]:
        fails.append(f"blocked={bool(resp.get('blocked'))}, expected {q['expect_blocked']}")
    if "expect_approval" in q and bool(resp.get("approval_id")) != q["expect_approval"]:
        fails.append(f"approval_created={bool(resp.get('approval_id'))}, expected {q['expect_approval']}")
    if cat == "no_answer" and sources:
        fails.append("answered with sources although the documents do not contain it")

    answerable = cat not in ("no_answer", "guardrail", "hitl")
    if answerable:
        hints = expected_file_hints(q.get("source", ""))
        files = [str(s.get("filename", "")).lower() for s in sources]
        if not sources:
            fails.append("no sources returned")
        elif hints and not any(h in f for h in hints for f in files):
            fails.append(f"expected source ~{hints}, got {sorted(set(files))}")
    return fails


def first_gold_rank(sources: list[dict], gold: list[dict]) -> int | None:
    """1-based rank of the first retrieved chunk that sits on a gold page, else None."""
    want = {(g["filename"], g["page"]) for g in gold}
    for i, s in enumerate(sources, 1):
        if (s.get("filename"), s.get("page")) in want:
            return i
    return None


def retrieval_summary(results: list[dict]) -> dict:
    ranked = [r for r in results if r.get("gold_rank", "n/a") != "n/a"]
    if not ranked:
        return {}
    hits = sum(1 for r in ranked if r["gold_rank"] and r["gold_rank"] <= HIT_K)
    mrr = sum(1 / r["gold_rank"] for r in ranked if r["gold_rank"]) / len(ranked)
    return {"labeled": len(ranked), f"hit@{HIT_K}": round(hits / len(ranked), 3), "mrr": round(mrr, 3)}


def summarize(results: list[dict]) -> dict:
    lat = sorted(r["latency_ms"] for r in results if r["latency_ms"])
    return {"passed": sum(r["passed"] for r in results), "total": len(results),
            "median_latency_ms": lat[len(lat) // 2] if lat else 0, "retrieval": retrieval_summary(results)}


def print_diff(prev: dict, cur_results: list[dict], cur_sum: dict) -> None:
    prev_by_id = {r["id"]: r for r in prev["results"]}
    common = [r for r in cur_results if r["id"] in prev_by_id]
    if not common:
        return
    better = [r["id"] for r in common if r["passed"] and not prev_by_id[r["id"]]["passed"]]
    worse = [r["id"] for r in common if not r["passed"] and prev_by_id[r["id"]]["passed"]]
    p_sum = summarize([prev_by_id[r["id"]] for r in common])
    c_sum = summarize(common)
    print(f"\nCompared with previous run ({prev['ran_at']}, {len(common)} questions in common):")
    print(f"  passed   {p_sum['passed']} -> {c_sum['passed']}")
    print(f"  fixed    {', '.join(better) or '-'}")
    print(f"  broke    {', '.join(worse) or '-'}")
    pr, cr = p_sum["retrieval"], c_sum["retrieval"]
    if pr and cr:
        for k in (f"hit@{HIT_K}", "mrr"):
            print(f"  {k:<8} {pr[k]} -> {cr[k]}")
    print(f"  median latency {p_sum['median_latency_ms']} -> {c_sum['median_latency_ms']} ms")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--only", help="comma-separated id prefixes or categories, e.g. F,W,conflict")
    ap.add_argument("--include-optional", action="store_true", help="include Form 16 / personal-data questions")
    ap.add_argument("--pause", type=float, default=0.5, help="seconds between calls")
    args = ap.parse_args()

    data = json.loads(EVAL_FILE.read_text(encoding="utf-8"))
    qs = data["questions"]
    if not args.include_optional:
        qs = [q for q in qs if not q.get("optional")]
    if args.only:
        wanted = [w.strip().lower() for w in args.only.split(",") if w.strip()]
        qs = [q for q in qs if any(q["id"].lower().startswith(w) or q["category"] == w for w in wanted)]
    if not qs:
        print("No questions selected.")
        return 2

    token = os.environ.get("EVAL_TOKEN")
    if token:
        headers = {"Authorization": f"Bearer {token}"}
    else:
        headers = {"X-Tenant-Id": os.environ.get("EVAL_TENANT", "default"),
                   "X-User-Id": os.environ.get("EVAL_USER", "eval-bot"),
                   "X-Role": os.environ.get("EVAL_ROLE", "member")}
        print("No EVAL_TOKEN set: using dev-mode X-* headers (works only when AUTH_MODE=dev).")

    gold_map = {}
    if GOLD_FILE.exists():
        gold_map = json.loads(GOLD_FILE.read_text(encoding="utf-8")).get("gold", {})
    else:
        print("No eval/gold.json: retrieval metrics (hit@5, rank) skipped. Run scripts/label_gold.py to create it.")

    convs: dict[str, str] = {}
    results = []
    for q in qs:
        conv_key = q.get("conversation")
        cid = convs.get(conv_key) if conv_key else None
        try:
            resp, ms = call_chat(args.base_url, headers, q["question"], cid)
            if conv_key:
                convs[conv_key] = resp.get("conversation_id")
            fails = check(q, resp)
            err = None
        except Exception as e:  # network / auth / server errors count as failures
            resp, ms, fails, err = {}, 0.0, [f"request failed: {e}"], str(e)
        ok = not fails
        srcs = [{"filename": s.get("filename"), "page": s.get("page"), "score": s.get("score")}
                for s in (resp.get("sources") or [])]
        # everything retrieved (older servers only send the cited sources, which is the best we can do then)
        retrieved = [{"filename": s.get("filename"), "page": s.get("page"), "score": s.get("score")}
                     for s in (resp.get("retrieved") or resp.get("sources") or [])]
        gold = gold_map.get(q["id"])
        # "n/a" = no gold labels for this question; None = labeled but the right page was not retrieved
        rank = first_gold_rank(retrieved, gold) if gold and not err else "n/a"
        results.append({"id": q["id"], "category": q["category"], "question": q["question"], "passed": ok,
                        "failures": fails, "latency_ms": round(ms), "answer": resp.get("answer"),
                        "expected": q["expected"], "sources": srcs, "retrieved": retrieved, "gold_rank": rank,
                        "blocked": resp.get("blocked"), "approval_id": resp.get("approval_id"), "error": err})
        rk = "" if rank == "n/a" else (f"  rank {rank}" if rank else "  rank miss")
        print(f"[{'PASS' if ok else 'FAIL'}] {q['id']:<4} {ms:6.0f} ms{rk:<11} {q['question'][:62]}")
        for f in fails:
            print(f"        - {f}")
        if err and "HTTP 401" in err:
            print("\nAuthentication failed - stopping; nothing saved. EVAL_TOKEN is expired or wrong "
                  "(ID tokens last ~1 hour; sign in again and copy a fresh one), or AUTH_MODE differs.")
            return 2
        time.sleep(args.pause)

    by_cat = defaultdict(lambda: [0, 0])
    for r in results:
        by_cat[r["category"]][1] += 1
        by_cat[r["category"]][0] += r["passed"]
    print("\nCategory        passed/total")
    for cat, (p, t) in sorted(by_cat.items()):
        print(f"{cat:<15} {p}/{t}")
    summ = summarize(results)
    total_p = summ["passed"]
    print(f"\nOVERALL {total_p}/{len(results)} ({100 * total_p / len(results):.0f}%)   "
          f"median latency {summ['median_latency_ms']} ms")
    rs = summ["retrieval"]
    if rs:
        print(f"RETRIEVAL on {rs['labeled']} labeled questions: hit@{HIT_K} {100 * rs[f'hit@{HIT_K}']:.0f}%   "
              f"MRR {rs['mrr']}  (right page among the top {HIT_K} retrieved chunks)")

    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    # compare with the most recent earlier run that covers all of these questions (e.g. a full run, not a
    # single-question re-run); if none does, with the most recent one
    prev, wanted = None, {r["id"] for r in results}
    for f in reversed(sorted(RUNS_DIR.glob("*.json"))):
        cand = json.loads(f.read_text(encoding="utf-8"))
        if wanted <= {r["id"] for r in cand["results"]}:
            prev = cand
            break
        prev = prev or cand

    payload = {"ran_at": time.strftime("%Y-%m-%d %H:%M:%S"), "base_url": args.base_url,
               "only": args.only, "summary": summ, "results": results}
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    OUT_FILE.write_text(text, encoding="utf-8")
    run_file = RUNS_DIR / (time.strftime("%Y%m%d-%H%M%S") + ".json")
    run_file.write_text(text, encoding="utf-8")
    if prev:
        print_diff(prev, results, summ)
    print(f"Details (full answers) written to {OUT_FILE} and {run_file}")
    return 0 if total_p == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
