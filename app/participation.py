"""Participation pages: my sports (FR-15), joining and leaving matches
(FR-16, FR-17, FR-28) and my matches (FR-19).

The SQL is Yusuf Cavus's db/crud/participation_crud.sql, loaded by its
-- @TAG and run unchanged; this module only wires it to Flask routes
(wiring by Regaip Cuma Erdihan). Join, guest change and leave run in one
transaction that first locks the match row (@C-MP-1a), as the SQL file
requires.
"""
from datetime import datetime, timezone

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import execute, query, query_one, run_transaction
from .helpers import current_user, flash_db_error, flash_result, me_id, to_int
from .sql import load

bp = Blueprint("play", __name__)


def P():
    return load("participation_crud.sql")


# helper reads for the pages (not part of the CRUD file)
MISSING_SPORTS_SQL = """
SELECT s.sport_id, s.name FROM sports s
WHERE s.is_active
  AND NOT EXISTS (SELECT 1 FROM player_sports ps
                  WHERE ps.user_id = %(user_id)s AND ps.sport_id = s.sport_id)
ORDER BY s.sport_id
"""
POSITIONS_SQL = """
SELECT p.position_id, p.sport_id, p.name, s.name AS sport
FROM positions p JOIN sports s ON s.sport_id = p.sport_id
ORDER BY p.sport_id, p.position_id
"""
MATCH_SQL = """
SELECT m.match_id, m.title, m.description, m.status, m.starts_at, m.ends_at,
       m.capacity, m.confirmed_count, m.capacity - m.confirmed_count AS free_spots,
       m.min_skill, m.max_skill, m.fee_per_player, m.organizer_id,
       s.sport_id, s.name AS sport, v.venue_id, v.name AS venue, v.district, c.name AS court,
       pp.first_name || ' ' || pp.last_name AS organizer,
       (m.status = 'scheduled' AND m.starts_at > now()) AS is_open,
       (m.status IN ('scheduled', 'completed')
        AND now() BETWEEN m.ends_at AND m.ends_at + INTERVAL '72 hours') AS result_open
FROM matches m
JOIN courts c  ON c.court_id = m.court_id
JOIN venues v  ON v.venue_id = c.venue_id
JOIN sports s  ON s.sport_id = c.sport_id
LEFT JOIN player_profiles pp ON pp.user_id = m.organizer_id
WHERE m.match_id = %(match_id)s
"""
MY_PARTICIPATION_SQL = """
SELECT status, guest_count, guest_note FROM match_participants
WHERE match_id = %(match_id)s AND user_id = %(user_id)s
"""
MY_LEVEL_SQL = """
SELECT skill_level FROM player_sports
WHERE user_id = %(user_id)s AND sport_id = %(sport_id)s
"""
CLASH_SQL = """
SELECT om.title, om.starts_at, om.ends_at FROM match_participants o
JOIN matches om ON om.match_id = o.match_id
WHERE o.user_id = %(user_id)s AND o.status = 'confirmed' AND om.status = 'scheduled'
  AND om.match_id <> %(match_id)s
  AND tstzrange(om.starts_at, om.ends_at, '[)') && tstzrange(%(starts_at)s, %(ends_at)s, '[)')
LIMIT 1
"""


def _sport_form():
    f = request.form
    return {"skill_level": to_int(f.get("skill_level")),
            "position_id": to_int(f.get("position_id")),
            "looking_for_team": f.get("looking_for_team") == "on"}


def _back(match_id):
    return redirect(url_for("play.match_page", match_id=match_id))


# ---------------------------------------------------------------- player_sports

@bp.get("/me/sports")
def my_sports():
    """R-PS-1: my sports with level and position (FR-15)."""
    p = {"user_id": me_id()}
    return render_template("play/my_sports.html",
                           rows=query(P()["R-PS-1"], p),
                           missing=query(MISSING_SPORTS_SQL, p),
                           positions=query(POSITIONS_SQL))


def _sport_write(tag, ok, refused, **params):
    try:
        rows = execute(P()[tag], {"user_id": me_id(), **params})
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        flash_result(rows, ok, refused)
    return redirect(url_for("play.my_sports"))


@bp.post("/me/sports/add")
def add_sport():
    """C-PS-1: add a sport; PK, CHECK and composite FK guard it (BR-06)."""
    return _sport_write("C-PS-1", sport_id=to_int(request.form.get("sport_id")),
                        **_sport_form(), ok="Sport added to your profile.",
                        refused="Sport not added.")


@bp.post("/me/sports/<int:sport_id>/update")
def update_sport(sport_id):
    """U-PS-1: change level, position, looking-for-team flag."""
    return _sport_write("U-PS-1", sport_id=sport_id, **_sport_form(),
                        ok="Sport updated.",
                        refused="This sport is not in your profile.")


@bp.post("/me/sports/<int:sport_id>/delete")
def delete_sport(sport_id):
    """D-PS-1: remove a sport unless an upcoming confirmed match needs it."""
    return _sport_write("D-PS-1", sport_id=sport_id, ok="Sport removed.",
                        refused="Not removed: you have an upcoming match in "
                                "this sport. Leave the match first.")


# ---------------------------------------------------------------- match_participants

def _join_closed(m, mine, my_level):
    """Why the match page offers no join form (FR-16), or None. The join
    statement C-MP-1b checks the same rules again."""
    if m["status"] == "cancelled":
        return "This match was cancelled."
    if not m["is_open"]:
        started = m["status"] == "scheduled" and m["ends_at"] > datetime.now(timezone.utc)
        return "This match has already started." if started else "This match is over."
    if current_user() is None or (mine and mine["status"] == "confirmed"):
        return None
    if mine and mine["status"] == "removed":
        return "The organizer removed you from this match; you cannot rejoin."
    if m["free_spots"] < 1:
        return "This match is full."
    if my_level is None:
        return f"To join, add {m['sport']} to My sports first."
    if m["min_skill"] is not None and not m["min_skill"] <= my_level["skill_level"] <= m["max_skill"]:
        return (f"Your level ({my_level['skill_level']}) is outside the range of this match "
                f"({m['min_skill']}–{m['max_skill']}).")
    return None


@bp.get("/matches/<int:match_id>")
def match_page(match_id):
    """Match details + R-MP-1 participants + my join/guest/leave forms.
    Guests can open upcoming matches; names and notes are left out for them."""
    p = {"match_id": match_id, "user_id": me_id()}
    match = query_one(MATCH_SQL, p)
    if match is None:
        abort(404)
    participants = query(P()["R-MP-1"], p)
    if current_user() is None:
        if match["status"] != "scheduled":
            return redirect(url_for("accounts.login"))
        match["organizer"] = None
        participants = [{**x, "player": f"Player {i}", "guest_note": None}
                        for i, x in enumerate(participants, 1)]
    mine = query_one(MY_PARTICIPATION_SQL, p)
    my_level = query_one(MY_LEVEL_SQL, {**p, "sport_id": match["sport_id"]})
    return render_template(
        "play/match.html", m=match,
        participants=participants,
        mine=mine, my_level=my_level, closed=_join_closed(match, mine, my_level),
        positions=[x for x in query(POSITIONS_SQL) if x["sport_id"] == match["sport_id"]],
    )


GUESTS_NOT_CONFIRMED = ("To bring guests, tick the box: you are responsible for your "
                        "guests under 18 (BR-25).")


def _guest_form():
    """Guest fields of the join and guest forms (FR-28, BR-25)."""
    count = to_int(request.form.get("guest_count")) or 0
    return {"guest_count": count,
            "guest_note": (request.form.get("guest_note", "").strip() or None) if count else None,
            "guests_ok": request.form.get("guest_responsibility") == "yes"}


def _join_refusal(conn, m, p):
    """C-MP-1b returned 0 rows: find which FR-16 / BR-11 rule failed."""
    mine = conn.execute(MY_PARTICIPATION_SQL, p).fetchone()
    if mine and mine["status"] == "confirmed":
        return "You have already joined this match."
    if mine and mine["status"] == "removed":
        return "The organizer removed you from this match; you cannot rejoin."
    if p["guest_count"] and not p["guests_ok"]:
        return GUESTS_NOT_CONFIRMED
    if m["status"] != "scheduled":
        return f"The match is {m['status']}."
    if m["starts_at"] <= datetime.now(timezone.utc):
        return "The match has already started."
    need = 1 + p["guest_count"]
    free = m["capacity"] - m["confirmed_count"]
    if free < need:
        return f"Not enough free spots: {free} left, you need {need}."
    level = conn.execute(MY_LEVEL_SQL, {**p, "sport_id": m["sport_id"]}).fetchone()
    if level is None:
        return "This sport is not in your profile (add it in My sports)."
    if m["min_skill"] is not None and not m["min_skill"] <= level["skill_level"] <= m["max_skill"]:
        return (f"Your level ({level['skill_level']}) is outside the match "
                f"range {m['min_skill']}–{m['max_skill']}.")
    clash = conn.execute(CLASH_SQL, {**p, "starts_at": m["starts_at"],
                                     "ends_at": m["ends_at"]}).fetchone()
    if clash:
        return (f"You already play '{clash['title']}' at that time "
                f"({clash['starts_at']:%d.%m %H:%M}–{clash['ends_at']:%H:%M}).")
    return "The position does not belong to this sport."


@bp.post("/matches/<int:match_id>/join")
def join(match_id):
    """C-MP-1a (lock match row) + C-MP-1b (checked insert) in one transaction."""
    p = {"match_id": match_id, "user_id": me_id(), **_guest_form(),
         "position_id": to_int(request.form.get("position_id"))}

    def work(conn):
        m = conn.execute(P()["C-MP-1a"], p).fetchone()
        if m is None:
            abort(404)
        rows = conn.execute(P()["C-MP-1b"], p).fetchall()
        return rows, None if rows else _join_refusal(conn, m, p)

    try:
        rows, reason = run_transaction(work)
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        flash_result(rows, "You joined the match"
                     + (f" with {p['guest_count']} guest(s)." if p["guest_count"] else "."),
                     f"Could not join: {reason}")
    return _back(match_id)


@bp.post("/matches/<int:match_id>/guests")
def change_guests(match_id):
    """C-MP-1a + U-MP-1: change +1 guests (FR-28)."""
    p = {"match_id": match_id, "user_id": me_id(), **_guest_form()}

    def work(conn):
        conn.execute(P()["C-MP-1a"], p)
        return conn.execute(P()["U-MP-1"], p).fetchall()

    try:
        rows = run_transaction(work)
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        flash_result(rows, "Guests updated.",
                     GUESTS_NOT_CONFIRMED if p["guest_count"] and not p["guests_ok"]
                     else "Not changed: not enough free spots, or the match has started.")
    return _back(match_id)


@bp.post("/matches/<int:match_id>/leave")
def leave(match_id):
    """C-MP-1a + U-MP-2: leave the match, guests leave too (FR-17)."""
    p = {"match_id": match_id, "user_id": me_id()}

    def work(conn):
        m = conn.execute(P()["C-MP-1a"], p).fetchone()
        return m, conn.execute(P()["U-MP-2"], p).fetchall()

    try:
        m, rows = run_transaction(work)
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        organizer = m is not None and query_one(
            "SELECT organizer_id FROM matches WHERE match_id = %(match_id)s", p
        )["organizer_id"] == p["user_id"]
        flash_result(rows, "You left the match; your spots are free again.",
                     "The organizer cannot leave their own match." if organizer
                     else "Not possible: you are not in this match or it has started.")
    return _back(match_id)


@bp.get("/me/matches")
def my_matches():
    """R-MP-2: my upcoming and past matches (FR-19)."""
    return render_template("play/my_matches.html",
                           rows=query(P()["R-MP-2"], {"user_id": me_id()}))
