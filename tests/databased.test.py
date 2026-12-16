"""Database smoke test. Run from D:\\RAG:  python tests/databased.test.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg

from app.config import settings


def test_connection():
    assert settings.database_url, "DATABASE_URL is empty in .env"
    with psycopg.connect(settings.database_url, sslmode="require", connect_timeout=10) as conn:
        version = conn.execute("SELECT version()").fetchone()[0]
        db = conn.execute("SELECT current_database()").fetchone()[0]
        print(f"connected to '{db}': {version[:40]}")
        ext = conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
        print(f"pgvector: {ext[0] if ext else 'NOT installed'}")


if __name__ == "__main__":
    test_connection()
    print("Database is working.")
