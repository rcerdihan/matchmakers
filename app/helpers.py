"""Small helpers shared by the route modules."""
import re

import psycopg
from flask import flash, g, session
from jinja2.ext import Extension

from .db import query_one

_USER_SQL = """
SELECT u.user_id, u.role,
       COALESCE(pp.first_name || ' ' || pp.last_name, u.email) AS name
FROM users u
LEFT JOIN player_profiles pp ON pp.user_id = u.user_id
WHERE u.user_id = %(user_id)s AND u.status = 'active'
  AND u.session_version = %(session_version)s
"""


def current_user():
    """Return the active user for the current session, if any."""
    if "me" not in g:
        user_id = session.get("user_id")
        g.me = query_one(_USER_SQL, {
            "user_id": user_id, "session_version": session.get("session_version")
        }) if user_id is not None else None
    return g.me


def me_id():
    """My user_id, or None for a guest."""
    user = current_user()
    return user["user_id"] if user else None


def is_admin():
    """Only decides what the page shows: the SQL checks the role again (NFR-02)."""
    user = current_user()
    return user is not None and user["role"] == "admin"


class CsrfForms(Extension):
    """Puts the hidden CSRF token into every <form method="post"> of the
    templates, so that no form can be forgotten (NFR-01). Forms that already
    start with the token stay as they are."""

    _form = re.compile(r'''(<form\b(?:[^>"]|"[^"]*")*\bmethod="post"(?:[^>"]|"[^"]*")*>)'''
                       r'''(?!\s*<input type="hidden" name="csrf_token")''', re.IGNORECASE)

    def preprocess(self, source, name, filename=None):
        return self._form.sub(
            r'\1<input type="hidden" name="csrf_token" value="{{ account_csrf() }}">', source)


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
