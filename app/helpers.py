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


# constraint -> what the user reads; the page never shows a constraint name (NFR-07)
CONSTRAINT_TEXTS = {
    "player_sports_pkey": "This sport is already in your profile.",
    "player_sports_user_id_fkey": "Only accounts with a player profile can add sports.",
    "player_sports_sport_id_fkey": "This sport is not available.",
    "ps_position_fk": "This position belongs to another sport. Choose a position of the sport you picked.",
    "ps_skill_chk": "Choose a level from 1 to 5.",
    "mp_guests_chk": "You can bring at most 2 guests.",
    "mp_side_chk": "A side is A or B.",
    "sports_name_uq": "A sport with this name already exists.",
    "sports_team_size_chk": "Players per side must be a number from 1 to 11.",
    "positions_code_uq": "This sport already has a position with this code.",
    "positions_name_uq": "This sport already has a position with this name.",
    "teams_name_uq": "Another team of this sport already has this name.",
    "teams_max_members_chk": "A team has 2 to 40 members.",
    "msg_body_chk": "A message has 1 to 1000 characters.",
    "msg_self_chk": "You cannot send a message to yourself.",
}


def flash_db_error(err):
    """Tell the user in plain words why PostgreSQL refused a change."""
    if err.diag.constraint_name in CONSTRAINT_TEXTS:
        text = CONSTRAINT_TEXTS[err.diag.constraint_name]
    elif isinstance(err, psycopg.errors.RaiseException):      # our triggers: written for users
        text = err.diag.message_primary[:1].upper() + err.diag.message_primary[1:].rstrip(".") + "."
    elif isinstance(err, psycopg.errors.UniqueViolation):
        text = "This already exists."
    elif isinstance(err, psycopg.errors.NotNullViolation):
        text = "Fill in every required field."
    elif isinstance(err, psycopg.errors.DataError):
        text = "A value is too long or out of range."
    else:
        text = "This change could not be saved because it breaks one of the rules."
    flash(text, "error")
