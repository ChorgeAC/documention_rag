"""Apply SQL files in migrations/ in order, once each.

Run from D:\\RAG:  python scripts/migrate.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psycopg

from app.config import settings

MIGRATIONS = ROOT / "migrations"


def main() -> None:
    if not settings.database_url:
        sys.exit("DATABASE_URL is empty in .env")
    files = sorted(MIGRATIONS.glob("*.sql"))
    with psycopg.connect(settings.database_url, sslmode="require", connect_timeout=10) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        conn.commit()
        applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
        pending = [f for f in files if f.name not in applied]
        if not pending:
            print("Nothing to apply; schema is up to date.")
            return
        for f in pending:
            print(f"Applying {f.name} ...")
            with conn.transaction():  # each migration is atomic
                conn.execute(f.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (f.name,))
        print(f"Applied {len(pending)} migration(s).")


if __name__ == "__main__":
    main()
