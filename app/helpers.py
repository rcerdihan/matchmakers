"""Small helpers shared by the route modules.

Current user: until the login pages (Ferhat) are in place, the app acts as
the fixed seed user demo@matchmakers.test. Once login stores the user id
in the session, current_user() picks it up without any route changing.
"""
import psycopg
from flask import flash, g, session

from .db import query_one

DEMO_EMAIL = "demo@matchmakers.test"

_USER_SQL = """
SELECT u.user_id, u.role,
       COALESCE(pp.first_name || ' ' || pp.last_name, u.email) AS name
FROM users u
LEFT JOIN player_profiles pp ON pp.user_id = u.user_id
WHERE (%(user_id)s::bigint IS NOT NULL AND u.user_id = %(user_id)s::bigint)
   OR (%(user_id)s::bigint IS NULL     AND u.email   = %(email)s)
"""


def current_user():
    """The signed-in user as {user_id, role, name}; the demo user for now."""
    if "me" not in g:
        g.me = query_one(_USER_SQL, {"user_id": session.get("user_id"),
                                     "email": DEMO_EMAIL})
    return g.me


def me_id():
    return current_user()["user_id"]


def is_admin():
    """Only decides what the page shows: the SQL checks the role again (NFR-02)."""
    return current_user()["role"] == "admin"


def to_int(value):
    """Form/query value -> int, or None when empty or not a number."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def flash_result(rows, ok, refused):
    """Flash the outcome of a write: RETURNING rows -> ok, 0 rows -> refused."""
    flash(ok if rows else refused, "ok" if rows else "error")
    return rows


def flash_db_error(err):
    """Show a constraint/trigger error raised by PostgreSQL to the user."""
    kind = {
        psycopg.errors.UniqueViolation: "Already exists",
        psycopg.errors.CheckViolation: "Rule violated",
        psycopg.errors.ForeignKeyViolation: "Invalid reference",
        psycopg.errors.NotNullViolation: "Missing value",
        psycopg.errors.ExclusionViolation: "Time clash",
    }.get(type(err), "Database error")
    detail = err.diag.message_primary or str(err)
    constraint = err.diag.constraint_name
    flash(f"{kind}: {detail}" + (f" ({constraint})" if constraint else ""), "error")
