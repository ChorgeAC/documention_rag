"""One-off: copy all Atlas data from an OLD Postgres (e.g. RDS) into the NEW one in DATABASE_URL (e.g. Supabase).

Run from D:\\RAG after `python scripts/migrate.py` has created the schema on the NEW database:

    $env:SOURCE_DATABASE_URL = "<old RDS connection string>"   # this PowerShell session only, never a file
    python scripts/copy_db.py            # dry run: shows both hosts and row counts, changes nothing
    python scripts/copy_db.py --yes      # EMPTIES the new tables, then copies everything over

The OLD database is only read. The NEW one (DATABASE_URL from .env) is overwritten, so check the host shown.
"""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psycopg

from app.config import settings

# Parents before children (foreign keys).
TABLES = ["tenants", "users", "documents", "conversations", "messages",
          "approvals", "feedback", "audit_events", "chunks"]
SERIAL = {"users": "id", "audit_events": "id", "chunks": "id"}  # BIGSERIAL columns


def host(url: str) -> str:
    return urlsplit(url).hostname or "?"


def counts(conn) -> dict[str, int]:
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}


def main() -> None:
    src_url = os.environ.get("SOURCE_DATABASE_URL", "")
    dst_url = settings.database_url
    if not src_url or not dst_url:
        sys.exit("Set SOURCE_DATABASE_URL (old DB) in this shell and DATABASE_URL (new DB) in .env")
    if src_url == dst_url or host(src_url) == host(dst_url):
        sys.exit("Source and target are the same database. Refusing to continue.")

    print(f"SOURCE (read only): {host(src_url)}")
    print(f"TARGET (overwritten): {host(dst_url)}")
    with psycopg.connect(src_url, sslmode="require", connect_timeout=15) as src, \
            psycopg.connect(dst_url, sslmode="require", connect_timeout=15) as dst:
        src.read_only = True
        before_src, before_dst = counts(src), counts(dst)
        print(f"\n{'table':15} {'source rows':>12} {'target rows (before)':>22}")
        for t in TABLES:
            print(f"{t:15} {before_src[t]:>12} {before_dst[t]:>22}")
        if "--yes" not in sys.argv:
            print("\nDry run only. Re-run with --yes to empty the TARGET tables and copy the data.")
            return

        with dst.transaction():  # all or nothing
            dst.execute(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
            for t in TABLES:
                cols = [r[0] for r in dst.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position", (t,))]
                col_list = ", ".join(f'"{c}"' for c in cols)
                with src.cursor().copy(f"COPY (SELECT {col_list} FROM {t}) TO STDOUT") as out, \
                        dst.cursor().copy(f"COPY {t} ({col_list}) FROM STDIN") as inp:
                    for block in out:
                        inp.write(block)
                if t in SERIAL:  # keep new IDs from colliding with copied ones
                    c = SERIAL[t]
                    dst.execute(f"SELECT setval(pg_get_serial_sequence('{t}', '{c}'), "
                                f"COALESCE(MAX({c}), 1), MAX({c}) IS NOT NULL) FROM {t}")
                print(f"copied {t}")
        # Commit explicitly: the `with connect()` block rolls back on ANY exception, including the
        # SystemExit raised by sys.exit() below, which would silently undo the whole copy.
        dst.commit()

        after = counts(dst)
        bad = [t for t in TABLES if after[t] != before_src[t]]
        print("\nRow counts match." if not bad else f"\nMISMATCH in: {bad}")
        sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
