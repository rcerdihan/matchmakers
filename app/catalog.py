"""Sports catalog and player discovery (Eren Yahya Yöndeş): FR-06 - FR-09.

CRUD statements come from db/crud/catalog_messaging.sql, the complex
queries Q-03 and Q-04 from db/complex_queries_m2.sql, both loaded by their
-- @TAG. The current user is passed as %(me)s and every admin statement
checks the role itself (NFR-02): a non-admin gets 0 rows, not a change.
"""
from datetime import datetime

import psycopg
from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   url_for)

from .db import execute, query, query_one
from .helpers import flash_db_error, flash_result, is_admin, me_id, to_int
from .sql import load

bp = Blueprint("catalog", __name__)


def C():
    return load("catalog_messaging.sql")


def Q():
    return load("../complex_queries_m2.sql")


# helper reads for the pages (not part of the CRUD file)
SPORT_SQL = """
SELECT sport_id, name, default_team_size, is_active
FROM sports WHERE sport_id = %(sport_id)s
"""
ACTIVE_SPORTS_SQL = "SELECT sport_id, name FROM sports WHERE is_active ORDER BY sport_id"
POSITIONS_OF_SPORT_SQL = """
SELECT position_id, name FROM positions WHERE sport_id = %(sport_id)s ORDER BY position_id
"""
DISTRICTS_SQL = """
SELECT DISTINCT district FROM player_profiles
WHERE city = %(city)s AND district IS NOT NULL ORDER BY district
"""


def _write(tag, ok, refused, in_use=None, **params):
    """Run one statement of catalog_messaging.sql with %(me)s; flash the outcome."""
    try:
        rows = execute(C()[tag], {"me": me_id(), **params})
    except psycopg.errors.ForeignKeyViolation as err:
        if in_use:
            flash(in_use, "error")
        else:
            flash_db_error(err)
        return []
    except psycopg.Error as err:
        flash_db_error(err)
        return []
    return flash_result(rows, ok, refused)


ADMIN_ONLY = "Only an admin can change the sports catalog."


def _typed(*names):
    """The named text fields with outer and double spaces removed, or None
    after a message when one of them is blank (a space passes `required`)."""
    values = {name: " ".join(request.form.get(name, "").split()) for name in names}
    if all(values.values()):
        return values
    flash("Enter a name." if names == ("name",) else "Enter a code and a name.", "error")
    return None


def _sport_back(sport_id):
    """Back to the sport's page, or to the list when the form named no sport."""
    if sport_id is None:
        return redirect(url_for("catalog.sports"))
    return redirect(url_for("catalog.sport_page", sport_id=sport_id))


# ---------------------------------------------------------------- sports (FR-06)

@bp.get("/sports")
def sports():
    """R-SP-1: active sports for everyone; admins also see retired ones."""
    rows = query(C()["R-SP-1"], {"include_inactive": is_admin()})
    return render_template("catalog/sports.html", rows=rows)


@bp.post("/sports")
def sport_create():
    """C-SP-1: add a sport (admin)."""
    typed = _typed("name")
    rows = typed and _write("C-SP-1", **typed,
                            default_team_size=to_int(request.form.get("default_team_size")),
                            ok="Sport added.", refused=ADMIN_ONLY)
    if rows:
        return redirect(url_for("catalog.sport_page", sport_id=rows[0]["sport_id"]))
    return redirect(url_for("catalog.sports"))


@bp.get("/sports/<int:sport_id>")
def sport_page(sport_id):
    """Sport details and R-PO-1: its positions with how many players prefer each."""
    sport = query_one(SPORT_SQL, {"sport_id": sport_id})
    if sport is None or (not sport["is_active"] and not is_admin()):
        abort(404)
    positions = query(C()["R-PO-1"], {"sport_id": sport_id})
    return render_template("catalog/sport.html", sport=sport, positions=positions)


@bp.post("/sports/<int:sport_id>/edit")
def sport_edit(sport_id):
    """U-SP-1: rename, change team size, (de)activate (admin)."""
    f, typed = request.form, _typed("name")
    if typed:
        _write("U-SP-1", sport_id=sport_id, **typed,
               default_team_size=to_int(f.get("default_team_size")),
               is_active=f.get("is_active") == "on",
               ok="Sport updated.", refused=ADMIN_ONLY)
    return _sport_back(sport_id)


@bp.post("/sports/<int:sport_id>/delete")
def sport_delete(sport_id):
    """D-SP-1: delete an unused sport (admin); a used one is protected by its FKs."""
    rows = _write("D-SP-1", sport_id=sport_id, ok="Sport deleted.", refused=ADMIN_ONLY,
                  in_use="This sport is used by courts, teams or players, so it cannot "
                         "be deleted (ON DELETE RESTRICT). Deactivate it instead.")
    if rows:
        return redirect(url_for("catalog.sports"))
    return redirect(url_for("catalog.sport_page", sport_id=sport_id))


# ---------------------------------------------------------------- positions (FR-07)

@bp.post("/sports/<int:sport_id>/positions")
def position_create(sport_id):
    """C-PO-1: add a position to a sport (admin)."""
    typed = _typed("code", "name")
    if typed:
        _write("C-PO-1", sport_id=sport_id, **typed, ok="Position added.", refused=ADMIN_ONLY)
    return _sport_back(sport_id)


@bp.post("/positions/<int:position_id>/edit")
def position_edit(position_id):
    """U-PO-1: rename a position (admin)."""
    typed = _typed("code", "name")
    if typed:
        _write("U-PO-1", position_id=position_id, **typed, ok="Position updated.", refused=ADMIN_ONLY)
    return _sport_back(to_int(request.form.get("sport_id")))


@bp.post("/positions/<int:position_id>/delete")
def position_delete(position_id):
    """D-PO-1: delete a position (admin); preferences that used it become NULL."""
    _write("D-PO-1", position_id=position_id,
           ok="Position deleted. Players who preferred it now have no preferred position.",
           refused=ADMIN_ONLY)
    return _sport_back(to_int(request.form.get("sport_id")))


# ---------------------------------------------------------------- dashboard (FR-09)

@bp.get("/sports/demand")
def position_demand():
    """Admin dashboard: R-DB-1 players per sport and level, R-DB-2 upcoming
    matches, fill rate and unreported matches, Q-04 position supply vs. demand."""
    if not is_admin():
        abort(403)
    return render_template("catalog/demand.html", players=query(C()["R-DB-1"]),
                           matches=query(C()["R-DB-2"]), rows=query(Q()["Q-04"]))


# ---------------------------------------------------------------- player search (FR-08)

def _slot(day, hour):
    """'2026-12-12' + '19:00' -> '2026-12-12 19:00' (read in Europe/Istanbul), else None."""
    try:
        return datetime.strptime(f"{day} {hour}", "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return None


@bp.get("/players")
def players():
    """Q-03: players of a sport by level, position, district and team flag,
    optionally only those who are free in a time slot."""
    a = request.args
    sport_id = to_int(a.get("sport_id")) or 1
    looking = {"yes": True, "no": False}.get(a.get("looking"))
    form = {
        "sport_id": sport_id,
        "min_level": min(max(to_int(a.get("min_level")) or 1, 1), 5),
        "max_level": min(max(to_int(a.get("max_level")) or 5, 1), 5),
        "position_id": to_int(a.get("position_id")),
        "city": a.get("city") or "İstanbul",
        "district": a.get("district") or None,
        "looking": looking,
        "day": a.get("day") or "",
        "start": a.get("start") or "",
        "end": a.get("end") or "",
    }
    slot_start, slot_end = _slot(form["day"], form["start"]), _slot(form["day"], form["end"])
    if form["day"] and not (slot_start and slot_end and slot_start < slot_end):
        flash("The time slot needs a date and a start time before the end time; "
              "it was ignored.", "error")
        slot_start = slot_end = None
    rows = query(Q()["Q-03"], {**form, "slot_start": slot_start, "slot_end": slot_end})
    return render_template(
        "catalog/players.html", rows=rows, form=form, slot=bool(slot_start),
        sports=query(ACTIVE_SPORTS_SQL),
        positions=query(POSITIONS_OF_SPORT_SQL, {"sport_id": sport_id}),
        districts=query(DISTRICTS_SQL, {"city": form["city"]}),
    )
