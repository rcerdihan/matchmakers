"""Database access: a psycopg connection pool and two small helpers.

Every query is raw SQL with bound parameters (%(name)s) - user input is
never concatenated into SQL (NFR-03). Timestamps are stored in UTC and
shown in Europe/Istanbul (BR-16, NFR-09), so each pooled connection sets
its session time zone.
"""
import atexit

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool = None


def init_app(app):
    global _pool
    _pool = ConnectionPool(
        conninfo=app.config["DATABASE_URL"],
        min_size=1,
        max_size=5,
        kwargs={
            "row_factory": dict_row,
            "options": "-c TimeZone=Europe/Istanbul",
        },
        open=True,
    )
    atexit.register(_pool.close)


def query(sql, params=None):
    """Run a SELECT and return all rows as dicts."""
    with _pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


def query_one(sql, params=None):
    """Run a SELECT and return the first row (or None)."""
    with _pool.connection() as conn:
        return conn.execute(sql, params).fetchone()
