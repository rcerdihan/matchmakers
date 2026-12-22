"""Organizer tools for a match (FR-18): remove a player, split the players
into balanced A/B sides, record attendance.

All SQL is in db/crud/participation_crud.sql (R-MP-3, U-MP-3 - U-MP-6),
loaded by its -- @TAG. Every statement checks inside the SQL that the
current user is the organizer of the match, so for anybody else it reads
or changes nothing (NFR-02); the routes only turn that into a message.
"""
import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import execute, query, query_one, run_transaction
from .helpers import flash_db_error, flash_result, me_id, to_int
from .sql import load

bp = Blueprint("lineup", __name__)

MATCH_SQL = """
SELECT m.match_id, m.title, m.status, m.starts_at, m.ends_at, m.organizer_id,
       m.capacity, m.confirmed_count, s.name AS sport, s.default_team_size,
       (m.status = 'scheduled' AND m.starts_at > now())                      AS before_start,
       (m.status IN ('scheduled', 'completed')
        AND now() BETWEEN m.starts_at AND m.ends_at + INTERVAL '72 hours')   AS attendance_open
FROM matches m
JOIN courts c ON c.court_id = m.court_id
JOIN sports s ON s.sport_id = c.sport_id
WHERE m.match_id = %(match_id)s
"""


def P():
    return load("participation_crud.sql")


def _back(match_id):
    return redirect(url_for("lineup.lineup", match_id=match_id))


@bp.get("/matches/<int:match_id>/lineup")
def lineup(match_id):
    """R-MP-3: players, sides, attendance and the suggested balanced sides."""
    p = {"match_id": match_id, "user_id": me_id()}
    m = query_one(MATCH_SQL, p)
    if m is None:
        abort(404)
    if m["organizer_id"] != p["user_id"]:
        flash("Only the organizer of this match can manage its players.", "error")
        return redirect(url_for("play.match_page", match_id=match_id))
    rows = query(P()["R-MP-3"], p)
    totals = {}
    for r in rows:
        side = r["team_side"] or "-"
        t = totals.setdefault(side, {"players": 0, "level": 0})
        t["players"] += 1 + r["guest_count"]
        t["level"] += r["level"] * (1 + r["guest_count"])
    suggested = {r["suggested_side"]: {"players": r["suggested_people"], "level": r["suggested_total"]}
                 for r in rows}
    return render_template("play/lineup.html", m=m, rows=rows,
                           totals=totals, suggested=suggested)


@bp.post("/matches/<int:match_id>/lineup/auto")
def auto_sides(match_id):
    """U-MP-3: apply the suggested balanced sides to every confirmed player."""
    try:
        rows = execute(P()["U-MP-3"], {"match_id": match_id, "user_id": me_id()})
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        flash_result(rows, f"Balanced sides applied to {len(rows)} players.",
                     "Not changed: only the organizer of a scheduled match can set sides.")
    return _back(match_id)


@bp.post("/matches/<int:match_id>/lineup/<int:player_id>/side")
def set_side(match_id, player_id):
    """U-MP-4: move one player to A or B, or clear the side."""
    side = request.form.get("team_side") or None
    try:
        rows = execute(P()["U-MP-4"], {"match_id": match_id, "user_id": me_id(),
                                       "player_id": player_id, "team_side": side})
    except psycopg.Error as err:        # mp_side_chk rejects anything but A / B
        flash_db_error(err)
    else:
        flash_result(rows, "Side saved.",
                     "Not changed: only the organizer of a scheduled match can set sides.")
    return _back(match_id)


@bp.post("/matches/<int:match_id>/lineup/<int:player_id>/remove")
def remove_player(match_id, player_id):
    """C-MP-1a + U-MP-5: remove a player before the start; their guests leave too."""
    p = {"match_id": match_id, "user_id": me_id(), "player_id": player_id}
    try:
        def work(conn):
            conn.execute(P()["C-MP-1a"], p)          # lock the match row first
            return conn.execute(P()["U-MP-5"], p).fetchall()
        rows = run_transaction(work)                  # retried after a deadlock (NFR-07)
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        flash_result(rows, "Player removed; their spots are free again and they cannot rejoin.",
                     "Not removed: the organizer cannot remove themself, and other players only before the match starts.")
    return _back(match_id)


@bp.post("/matches/<int:match_id>/attendance")
def record_attendance(match_id):
    """U-MP-6: ticked players attended, the other confirmed players did not."""
    present = [i for i in (to_int(v) for v in request.form.getlist("present")) if i is not None]
    try:
        rows = execute(P()["U-MP-6"], {"match_id": match_id, "user_id": me_id(),
                                       "present": present})
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        came = sum(1 for r in rows if r["attended"])
        flash_result(rows, f"Attendance saved: {came} of {len(rows)} players came.",
                     "Not saved: attendance can be recorded only by the organizer, "
                     "from the start of the match until 72 hours after its end.")
    return _back(match_id)
