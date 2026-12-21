import json
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.config import settings

pool = ConnectionPool(
    settings.database_url,
    kwargs={"sslmode": "require", "row_factory": dict_row, "connect_timeout": 10},
    min_size=1,
    max_size=10,
    open=False,
)


def open_pool() -> None:
    pool.open(wait=True, timeout=15)


def close_pool() -> None:
    pool.close()


@contextmanager
def get_conn():
    """Yields a connection; commits on success, rolls back on error."""
    with pool.connection() as conn:
        yield conn


def audit(conn, tenant_id: str, event_type: str, actor: str | None = None,
          entity_type: str | None = None, entity_id: str | None = None, details: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_events (tenant_id, actor, event_type, entity_type, entity_id, details) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        (tenant_id, actor, event_type, entity_type, entity_id, Jsonb(details or {})),
    )
