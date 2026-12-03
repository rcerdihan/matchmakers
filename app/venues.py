"""Venues, courts and matches (Ramazan Keskin): FR-10, FR-11.

Every statement comes from db/crud/venues_matches_crud.sql (loaded by its
-- @TAG). The current user is passed as %(user_id)s and the SQL itself
checks the rules (active court, own sport and level, no clash).
0 returned rows = refused; constraint errors raised by the DBMS (booked
court slot, capacity, ...) are shown as messages.
The open match finder (/matches) and the match page with join / leave are
in routes.py and participation.py.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import execute, query, query_one
from .helpers import flash_db_error, me_id, to_int
from .sql import load

bp = Blueprint("venues", __name__)


def V():
    return load("venues_matches_crud.sql")


def Q():
    """The complex queries of Milestone 2 (Q-01 - Q-11), run unchanged."""
    return load("../complex_queries_m2.sql")


# helper reads for the forms (not part of the CRUD file)
SPORTS_SQL = "SELECT sport_id, name, default_team_size FROM sports WHERE is_active ORDER BY sport_id"
PLACES_SQL = """
SELECT city, district FROM venues
WHERE is_active AND merged_into IS NULL
GROUP BY city, district
ORDER BY (city = 'İstanbul') DESC, city, district
"""
COURT_SQL = """
SELECT c.court_id, c.name, c.is_active, c.is_indoor, c.reference_price_per_hour,
       s.sport_id, s.name AS sport, s.default_team_size,
       v.venue_id, v.name AS venue, v.district, v.is_active AS venue_active,
       ps.skill_level AS my_level
FROM courts c
JOIN sports s ON s.sport_id = c.sport_id
JOIN venues v ON v.venue_id = c.venue_id
LEFT JOIN player_sports ps ON ps.user_id = %(user_id)s AND ps.sport_id = c.sport_id
WHERE c.court_id = %(court_id)s
"""
CLASH_SQL = """
SELECT om.title, om.starts_at, om.ends_at
FROM match_participants o
JOIN matches om ON om.match_id = o.match_id
WHERE o.user_id = %(user_id)s AND o.status = 'confirmed' AND om.status = 'scheduled'
  AND tstzrange(om.starts_at, om.ends_at, '[)')
   && tstzrange(%(starts_at)s::timestamptz,
                %(starts_at)s::timestamptz + make_interval(mins => %(duration_min)s::int), '[)')
LIMIT 1
"""
DURATIONS = [30, 60, 90, 120, 150, 180, 240, 300, 360]
ISTANBUL = timezone(timedelta(hours=3))   # Türkiye has no DST since 2016; no tzdata needed on Windows


def _text(name, limit=None):
    value = request.form.get(name, "").strip()
    return (value[:limit] if limit else value) or None


def _decimal(value):
    try:
        return Decimal(value) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _local_dt(value):
    """'2026-12-10T19:00' from <input type=datetime-local> -> naive datetime.
    The session time zone is Europe/Istanbul, so ::timestamptz reads it as
    local time and the database stores UTC (BR-16)."""
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


# ---------------------------------------------------------------- venues

@bp.get("/venues")
def venue_list():
    """R-V-1: browse venues by district, sport, indoor/outdoor, status, name (FR-10)."""
    a = request.args
    indoor = {"indoor": True, "outdoor": False}.get(a.get("indoor"))
    params = {"city": a.get("city") or "İstanbul", "district": a.get("district") or None,
              "sport_id": to_int(a.get("sport_id")), "indoor": indoor,
              "status": a.get("status") or None, "q": (a.get("q") or "").strip() or None}
    return render_template("venues/list.html", rows=query(V()["R-V-1"], params),
                           f=params, indoor=a.get("indoor") or "",
                           sports=query(SPORTS_SQL), places=query(PLACES_SQL))


@bp.get("/venues/popular")
def popular_venues():
    """Q-06 complex query: venues ranked by completed matches and average fill
    rate in the last 90 days; LEFT JOIN keeps venues without matches (FR-10)."""
    a = request.args
    params = {"city": "İstanbul", "district": a.get("district") or None,
              "sport_id": to_int(a.get("sport_id")),
              "indoor": {"indoor": True, "outdoor": False}.get(a.get("indoor")),
              "venue_status": a.get("status") or None}
    rows = query(Q()["Q-06"], params)
    return render_template("venues/popular.html", rows=rows[:30], total=len(rows), f=params,
                           indoor=a.get("indoor") or "",
                           sports=query(SPORTS_SQL), places=query(PLACES_SQL))


@bp.get("/venues/<int:venue_id>")
def venue_page(venue_id):
    """R-V-2 venue + R-C-1 its courts, each with a 'create match' link (FR-10)."""
    venue = query_one(V()["R-V-2"], {"venue_id": venue_id})
    if venue is None:
        abort(404)
    return render_template("venues/venue.html", v=venue,
                           courts=query(V()["R-C-1"], {"venue_id": venue_id}))


# ---------------------------------------------------------------- matches

def _match_form():
    f = request.form
    lo, hi = to_int(f.get("min_skill")), to_int(f.get("max_skill"))
    if lo is None or hi is None:          # a range needs both ends; else "any level"
        lo = hi = None
    return {"title": _text("title", 100) or "", "description": _text("description", 1000),
            "starts_at": _local_dt(f.get("starts_at")), "duration_min": to_int(f.get("duration_min")),
            "capacity": to_int(f.get("capacity")), "court_cost": _decimal(f.get("court_cost")),
            "min_skill": lo, "max_skill": hi}


def _create_refusal(court, p):
    """C-M-1 returned 0 rows: find which FR-11 / BR-11 rule failed."""
    if not court["is_active"] or not court["venue_active"]:
        return "this court is not active."
    if court["my_level"] is None:
        return f"{court['sport']} is not in your profile (add it in My sports)."
    if p["starts_at"] <= datetime.now(ISTANBUL).replace(tzinfo=None):
        return "the start time must be in the future."
    if p["min_skill"] is not None and not p["min_skill"] <= court["my_level"] <= p["max_skill"]:
        return (f"the skill range {p['min_skill']}–{p['max_skill']} must include "
                f"your own level ({court['my_level']}).")
    clash = query_one(CLASH_SQL, p)
    if clash:
        return (f"you already play '{clash['title']}' at that time "
                f"({clash['starts_at']:%d.%m %H:%M}–{clash['ends_at']:%H:%M}).")
    return "a rule of FR-11 failed."


@bp.route("/matches/new", methods=["GET", "POST"])
def new_match():
    """C-M-1: create a match on a court; the organizer joins in the same statement (FR-11)."""
    court_id = to_int(request.values.get("court_id"))
    court = query_one(COURT_SQL, {"court_id": court_id, "user_id": me_id()}) if court_id else None
    if court is None:
        flash("Choose a court on a venue page first.", "error")
        return redirect(url_for("venues.venue_list"))
    form = {"capacity": 2 * court["default_team_size"], "duration_min": 60}
    if request.method == "POST":
        p = {"user_id": me_id(), "court_id": court_id, **_match_form()}
        form = {**request.form}
        if not (p["title"] and p["starts_at"] and p["duration_min"] and p["capacity"]
                and p["court_cost"] is not None):
            flash("Title, start, duration, capacity and court cost are required.", "error")
        else:
            try:
                rows = execute(V()["C-M-1"], p)
            except psycopg.Error as err:
                flash_db_error(err)
            else:
                if rows:
                    m = rows[0]
                    flash(f"Match created. Fee per player (computed by the database): "
                          f"{m['fee_per_player']:.0f} TL.", "ok")
                    return redirect(url_for("play.match_page", match_id=m["match_id"]))
                flash("Not created: " + _create_refusal(court, p), "error")
    return render_template("organize/new_match.html", c=court, form=form, durations=DURATIONS)
