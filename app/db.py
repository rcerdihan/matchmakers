"""Database access: a psycopg connection pool and small helpers.

Every query is raw SQL with bound parameters (%(name)s) - user input is
never concatenated into SQL (NFR-03). Timestamps are stored in UTC and
shown in Europe/Istanbul (BR-16, NFR-09), so each pooled connection sets
its session time zone.
"""
import atexit
import random
import time
from contextlib import contextmanager

from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool = None


def init_app(app):
    global _pool
    _pool = ConnectionPool(
        conninfo=app.config["DATABASE_URL"],
        min_size=1,
        max_size=app.config.get("DB_POOL_SIZE", 5),
        timeout=10,                     # seconds to wait for a free connection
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


def execute(sql, params=None):
    """Run one INSERT/UPDATE/DELETE ... RETURNING in its own transaction.

    Returns the RETURNING rows; an empty list means the WHERE clause
    (ownership or business rule) did not match. Errors raised by the DBMS
    (constraints, triggers) roll the transaction back and propagate.
    """
    return run_transaction(lambda conn: conn.execute(sql, params).fetchall())


def run_transaction(work, retries=3):
    """Run work(conn) in one transaction and return its result (NFR-07).

    After a deadlock or a serialization failure PostgreSQL has rolled the
    whole transaction back, so it is safe to run it again (at most 3 times).
    """
    for attempt in range(retries + 1):
        try:
            with transaction() as conn:
                return work(conn)
        except (errors.DeadlockDetected, errors.SerializationFailure):
            if attempt == retries:
                raise
            time.sleep(random.uniform(0.01, 0.05) * (attempt + 1))


@contextmanager
def transaction():
    """One connection, one transaction: COMMIT on success, ROLLBACK on error.

    Used when several statements must be atomic, e.g. lock the match row
    with SELECT ... FOR UPDATE and then insert the participation.
    """
    with _pool.connection() as conn:
        with conn.transaction():
            yield conn
