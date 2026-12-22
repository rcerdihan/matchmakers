"""Messaging (Eren Yahya Yöndeş): match and team rooms, private inquiries,
moderation - FR-26, FR-27, BR-24.

Every write comes from db/crud/catalog_messaging.sql (loaded by its -- @TAG).
Who may post, read, delete or hide is decided inside the SQL statement with
%(me)s (NFR-02): changing an id in the URL cannot reach another room.
0 returned rows = refused; constraint errors (msg_body_chk, msg_self_chk,
...) are shown as messages.
"""
import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import execute, query, query_one
from .helpers import flash_db_error, flash_result, is_admin, me_id, to_int
from .sql import load

bp = Blueprint("messages", __name__)


def M():
    return load("catalog_messaging.sql")


# helper reads for the room header (not part of the CRUD file): the room's
# name, its owner (organizer / captain) and whether I am a room member
ROOM_SQL = {
    "match": """
        SELECT m.match_id AS room_id, m.title AS name, m.status,
               m.organizer_id AS owner_id,
               COALESCE(pp.first_name || ' ' || pp.last_name, 'Deleted user') AS owner,
               EXISTS (SELECT 1 FROM match_participants mp
                       WHERE mp.match_id = m.match_id AND mp.user_id = %(me)s
                         AND mp.status = 'confirmed') AS is_member
        FROM matches m
        LEFT JOIN player_profiles pp ON pp.user_id = m.organizer_id
        WHERE m.match_id = %(room_id)s
    """,
    "team": """
        SELECT t.team_id AS room_id, t.name, NULL AS status,
               t.captain_id AS owner_id,
               COALESCE(pp.first_name || ' ' || pp.last_name, 'Deleted user') AS owner,
               EXISTS (SELECT 1 FROM team_members tm
                       WHERE tm.team_id = t.team_id AND tm.user_id = %(me)s
                         AND tm.status = 'active') AS is_member
        FROM teams t
        LEFT JOIN player_profiles pp ON pp.user_id = t.captain_id
        WHERE t.team_id = %(room_id)s
    """,
}


def _room_ids(kind, room_id):
    """Exactly one of match_id / team_id is set (msg_room_chk)."""
    return {"match_id": room_id if kind == "match" else None,
            "team_id": room_id if kind == "team" else None}


def _write(tag, ok, refused, **params):
    try:
        rows = execute(M()[tag], {"me": me_id(), **params})
    except psycopg.Error as err:
        flash_db_error(err)
        return []
    return flash_result(rows, ok, refused)


def _body():
    """The typed text, or None after telling the user why it is refused. The
    browser sends every line break as two characters (CRLF); the 1000
    characters of msg_body_chk count it as one, like the text box does."""
    body = request.form.get("body", "").replace("\r\n", "\n").strip()
    if not body:
        flash("Write a message first.", "error")
    elif len(body) > 1000:
        flash("A message can have at most 1000 characters.", "error")
    else:
        return body
    return None


def _back():
    return redirect(request.referrer or url_for("messages.inbox"))


# ---------------------------------------------------------------- rooms (FR-26)

def _room_page(kind, room_id):
    me = me_id()
    room = query_one(ROOM_SQL[kind], {"room_id": room_id, "me": me})
    if room is None:
        abort(404)
    rows = query(M()["R-MS-1"], {"me": me, **_room_ids(kind, room_id)})
    return render_template("messages/room.html", kind=kind, room=room,
                           rows=rows, can_read=room["is_member"] or is_admin())


def _post(kind, room_id):
    body = _body()
    if body:
        _write("C-MS-1", body=body, **_room_ids(kind, room_id),
               ok="Message posted.",
               refused="Only confirmed participants of the match or active members "
                       "of the team can post in this room (BR-24).")
    return redirect(url_for(f"messages.{kind}_room", room_id=room_id))


@bp.get("/matches/<int:room_id>/room")
def match_room(room_id):
    """R-MS-1: the latest 50 messages of a match room."""
    return _room_page("match", room_id)


@bp.post("/matches/<int:room_id>/room")
def match_post(room_id):
    """C-MS-1: post in a match room (confirmed participants only)."""
    return _post("match", room_id)


@bp.get("/teams/<int:room_id>/room")
def team_room(room_id):
    """R-MS-1: the latest 50 messages of a team room."""
    return _room_page("team", room_id)


@bp.post("/teams/<int:room_id>/room")
def team_post(room_id):
    """C-MS-1: post in a team room (active members only)."""
    return _post("team", room_id)


# ---------------------------------------------------------------- private messages (FR-27)

@bp.post("/messages/private")
def send_private():
    """C-MS-2: an inquiry to the organizer / captain, or their reply."""
    f = request.form
    kind = "match" if f.get("match_id") else "team"
    room_id = to_int(f.get("match_id")) or to_int(f.get("team_id"))
    body = _body()
    if body:
        _write("C-MS-2", body=body, recipient_id=to_int(f.get("recipient_id")),
               **_room_ids(kind, room_id),
               ok="Private message sent.",
               refused="A private message must go to or come from the organizer of "
                       "the match or the captain of the team (BR-24).")
    return _back()


@bp.get("/me/messages")
def inbox():
    """R-MS-2: my private messages, sent and received."""
    return render_template("messages/inbox.html", rows=query(M()["R-MS-2"], {"me": me_id()}))


# ---------------------------------------------------------------- delete / moderation (FR-27)

@bp.post("/messages/<int:message_id>/delete")
def delete(message_id):
    """D-MS-1: the sender deletes their own message (soft delete)."""
    _write("D-MS-1", message_id=message_id, ok="Message deleted.",
           refused="You can only delete your own messages.")
    return _back()


@bp.post("/messages/<int:message_id>/hide")
def hide(message_id):
    """U-MS-1: an admin hides a message (moderation)."""
    _write("U-MS-1", message_id=message_id, is_hidden=True, ok="Message hidden.",
           refused="Only an admin can hide messages.")
    return _back()


@bp.post("/messages/<int:message_id>/show")
def show(message_id):
    """U-MS-1: an admin shows a hidden message again."""
    _write("U-MS-1", message_id=message_id, is_hidden=False, ok="Message visible again.",
           refused="Only an admin can show hidden messages.")
    return _back()
