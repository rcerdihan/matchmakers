"""Team pages (Regaip Cuma Erdihan): FR-20 - FR-24, FR-30.

Every statement comes from db/crud/teams.sql (loaded by its -- @TAG).
The current user is passed as %(me)s, and the SQL itself checks that the
user is allowed to do the action (captain, own request, ...). 0 returned
rows = refused; constraint and trigger errors are shown as messages.
"""
import psycopg
from flask import Blueprint, abort, redirect, render_template, request, url_for

from .db import execute, query, query_one, transaction
from .helpers import flash_db_error, flash_result, me_id, to_int
from .sql import load

bp = Blueprint("teams", __name__)


def T():
    return load("teams.sql")


# helper reads for the forms (not part of the CRUD file)
SPORTS_SQL = "SELECT sport_id, name FROM sports WHERE is_active ORDER BY sport_id"
CITIES_SQL = "SELECT DISTINCT city FROM teams ORDER BY city"
MY_STATUS_SQL = """
SELECT status FROM team_members
WHERE team_id = %(team_id)s AND user_id = %(me)s
"""


def _team_form():
    f = request.form
    return {
        "name": f.get("name", "").strip(),
        "sport_id": to_int(f.get("sport_id")),
        "city": f.get("city", "").strip(),
        "district": f.get("district", "").strip() or None,
        "description": f.get("description", "").strip() or None,
        "is_recruiting": f.get("is_recruiting") == "on",
        "max_members": to_int(f.get("max_members")),
    }


def _back(team_id):
    return redirect(url_for("teams.team_page", team_id=team_id))


def _write(tag, ok, refused, **params):
    """Run one statement of teams.sql with %(me)s and report the outcome."""
    try:
        rows = execute(T()[tag], {"me": me_id(), **params})
    except psycopg.Error as err:
        flash_db_error(err)
        return []
    return flash_result(rows, ok, refused)


# ---------------------------------------------------------------- reads

@bp.get("/teams")
def search():
    """R1: recruiting teams of a sport, optional city (FR-22)."""
    sport_id = to_int(request.args.get("sport_id")) or 1
    city = request.args.get("city") or None
    rows = query(T()["R1"], {"sport_id": sport_id, "city": city})
    return render_template("teams/search.html", rows=rows,
                           sports=query(SPORTS_SQL), cities=query(CITIES_SQL),
                           sport_id=sport_id, city=city)


@bp.get("/teams/<int:team_id>")
def team_page(team_id):
    """R2 details, R3 active members, R4 pending requests (captain only)."""
    p = {"team_id": team_id, "me": me_id()}
    team = query_one(T()["R2"], p)
    if team is None:
        abort(404)
    mine = query_one(MY_STATUS_SQL, p)
    return render_template(
        "teams/team.html", team=team,
        members=query(T()["R3"], p),
        pending=query(T()["R4"], p),
        my_status=mine["status"] if mine else None,
        is_captain=team["captain_id"] == p["me"],
    )


@bp.get("/me/teams")
def my_teams():
    """R5: my teams, requests and history (FR-24, FR-30)."""
    return render_template("teams/my_teams.html",
                           rows=query(T()["R5"], {"me": me_id()}))


# ---------------------------------------------------------------- create

@bp.route("/teams/new", methods=["GET", "POST"])
def create():
    """C1: team + captain membership in one statement (FR-20)."""
    form = {"city": "İstanbul", "max_members": 15, "is_recruiting": True}
    if request.method == "POST":
        form = _team_form()
        try:
            rows = execute(T()["C1"], {"me": me_id(), **form})
        except psycopg.Error as err:
            flash_db_error(err)
        else:
            flash_result(rows, "Team created. You are its captain.",
                         "You can only create a team for a sport in your "
                         "profile (add it in My sports).")
            if rows:
                return _back(rows[0]["team_id"])
    return render_template("teams/new.html", form=form, sports=query(SPORTS_SQL))


# ---------------------------------------------------------------- player actions

@bp.post("/teams/<int:team_id>/join")
def request_join(team_id):
    """U2: request to join (FR-22)."""
    _write("U2", team_id=team_id,
           ok="Join request sent to the captain.",
           refused="Request not possible: the team is not recruiting, you do "
                   "not play its sport, or you already have an open request, "
                   "membership or were removed.")
    return _back(team_id)


@bp.post("/teams/<int:team_id>/cancel")
def cancel_request(team_id):
    """D1: cancel my own pending request."""
    _write("D1", team_id=team_id, ok="Request cancelled.",
           refused="You have no pending request for this team.")
    return _back(team_id)


@bp.post("/teams/<int:team_id>/leave")
def leave(team_id):
    """U6: leave a team; the trigger blocks the captain (BR-13)."""
    _write("U6", team_id=team_id, ok="You left the team.",
           refused="You are not an active member of this team.")
    return _back(team_id)


# ---------------------------------------------------------------- captain actions

@bp.post("/teams/<int:team_id>/approve/<int:user_id>")
def approve(team_id, user_id):
    """U3: lock the team row, then approve if there is room (one transaction)."""
    p = {"team_id": team_id, "user_id": user_id, "me": me_id()}
    try:
        with transaction() as conn:
            locked = conn.execute(T()["U3a"], p).fetchone()
            rows = conn.execute(T()["U3b"], p).fetchall() if locked else []
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        flash_result(rows, "Request approved, the player is now a member.",
                     "Not approved: the team is full or the request is no "
                     "longer pending."
                     if locked else "Only the captain can approve requests.")
    return _back(team_id)


@bp.post("/teams/<int:team_id>/reject/<int:user_id>")
def reject(team_id, user_id):
    """U4: reject a pending request (captain)."""
    _write("U4", team_id=team_id, user_id=user_id, ok="Request rejected.",
           refused="Only the captain can reject a pending request.")
    return _back(team_id)


@bp.post("/teams/<int:team_id>/remove/<int:user_id>")
def remove(team_id, user_id):
    """U5: remove an active member (captain)."""
    _write("U5", team_id=team_id, user_id=user_id, ok="Member removed.",
           refused="Only the captain can remove an active member.")
    return _back(team_id)


@bp.post("/teams/<int:team_id>/transfer")
def transfer(team_id):
    """U7: give the captaincy to another active member."""
    _write("U7", team_id=team_id,
           new_captain=to_int(request.form.get("new_captain")),
           ok="Captaincy transferred.",
           refused="Captaincy can only go to an active member, by the captain.")
    return _back(team_id)


@bp.post("/teams/<int:team_id>/edit")
def edit(team_id):
    """U1: edit team settings (captain); max_members >= active members."""
    form = _team_form()
    form.pop("sport_id")
    _write("U1", team_id=team_id, **form, ok="Team updated.",
           refused="Not saved: only the captain can edit, and the maximum "
                   "cannot be lower than the current number of members.")
    return _back(team_id)


@bp.post("/teams/<int:team_id>/delete")
def delete(team_id):
    """D2: delete the team (captain); memberships go by ON DELETE CASCADE."""
    rows = _write("D2", team_id=team_id, ok="Team deleted.",
                  refused="Only the captain can delete the team.")
    if rows:
        return redirect(url_for("teams.my_teams"))
    return _back(team_id)
