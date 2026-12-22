"""Team pages (Regaip Cuma Erdihan): FR-20 - FR-24, FR-30.

Every statement comes from db/crud/teams.sql (loaded by its -- @TAG); the
pages also use the complex queries Q-10 (recruiting teams for me) and Q-11
(team activity) of db/complex_queries_m2.sql. The current user is passed as %(me)s, and the SQL itself checks that the
user is allowed to do the action (captain, own request, ...). 0 returned
rows = refused; constraint and trigger errors are shown as messages.
Form mistakes are shown next to the field and the typed values stay (NFR-09).
"""
import psycopg
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import execute, query, query_one, run_transaction
from .helpers import flash_db_error, flash_result, is_admin, me_id, to_int
from .sql import load

bp = Blueprint("teams", __name__)


def T():
    return load("teams.sql")


def Q():
    return load("../complex_queries_m2.sql")


# helper reads for the forms (not part of the CRUD file)
SPORTS_SQL = "SELECT sport_id, name FROM sports WHERE is_active ORDER BY sport_id"
PLACES_SQL = "SELECT DISTINCT city, district FROM teams ORDER BY city, district"
MY_SPORTS_SQL = """
SELECT s.sport_id, s.name, ps.skill_level, pos.name AS position
FROM player_sports ps
JOIN sports s           ON s.sport_id = ps.sport_id AND s.is_active
LEFT JOIN positions pos ON pos.position_id = ps.preferred_position_id
WHERE ps.user_id = %(me)s
ORDER BY s.sport_id
"""
MY_STATUS_SQL = """
SELECT status FROM team_members
WHERE team_id = %(team_id)s AND user_id = %(me)s
"""
JOIN_CHECK_SQL = """
SELECT s.name AS sport, t.is_recruiting,
       (SELECT COUNT(*) FROM team_members a
        WHERE a.team_id = t.team_id AND a.status = 'active') >= t.max_members AS is_full,
       EXISTS (SELECT 1 FROM player_sports ps
               WHERE ps.user_id = %(me)s AND ps.sport_id = t.sport_id)        AS plays,
       (SELECT status FROM team_members m
        WHERE m.team_id = t.team_id AND m.user_id = %(me)s)                   AS status
FROM teams t JOIN sports s ON s.sport_id = t.sport_id
WHERE t.team_id = %(team_id)s
"""


def _join_closed(team_id):
    """Why I cannot ask to join the team, or None. U2 checks the same rules."""
    c = query_one(JOIN_CHECK_SQL, {"team_id": team_id, "me": me_id()})
    if c is None:
        return "This team no longer exists."
    if c["status"] == "active":
        return "You are already a member of this team."
    if c["status"] == "pending":
        return "You already have an open request for this team."
    if c["status"] == "removed":
        return "The captain removed you from this team; you cannot ask again."
    if not c["is_recruiting"]:
        return "This team is not looking for players right now."
    if c["is_full"]:
        return "This team is full."
    if not c["plays"]:
        return f"To ask to join, add {c['sport']} to My sports first."
    return None


def _team_form():
    f = request.form
    return {
        "name": " ".join(f.get("name", "").split()),        # one space between words
        "sport_id": to_int(f.get("sport_id")),
        "city": f.get("city", "").strip(),
        "district": f.get("district", "").strip() or None,
        "description": f.get("description", "").replace("\r\n", "\n").strip() or None,
        "is_recruiting": f.get("is_recruiting") == "on",
        "max_members": to_int(f.get("max_members")),
    }


def _form_errors(form):
    """Field -> message for the values the CHECKs and VARCHAR limits refuse."""
    errors = {}
    if not 1 <= len(form["name"]) <= 60:
        errors["name"] = "Enter a team name of at most 60 characters."
    if not 1 <= len(form["city"]) <= 50:
        errors["city"] = "Enter a city of at most 50 characters."
    if len(form["district"] or "") > 50:
        errors["district"] = "Use at most 50 characters."
    if len(form["description"] or "") > 500:
        errors["description"] = "Use at most 500 characters."
    if form["max_members"] is None or not 2 <= form["max_members"] <= 40:
        errors["max_members"] = "Enter a number from 2 to 40."
    return errors


NAME_TAKEN = "Another team of this sport already has this name."


def _level(name):
    """Average-level filter: a number from 1 to 5, or None."""
    try:
        value = float(request.args.get(name) or "")
    except ValueError:
        return None
    return value if 1 <= value <= 5 else None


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
    """R1: teams of a sport by city, district, recruiting flag and average
    member level (FR-22), 20 per page. "Next" passes the last row shown and
    R1 continues after it (keyset pagination, no OFFSET)."""
    a = request.args
    searched = "sport_id" in a                  # first visit: recruiting only is ticked
    f = {"sport_id": to_int(a.get("sport_id")) or 1,
         "city": a.get("city") or None, "district": a.get("district") or None,
         "recruiting_only": a.get("recruiting") == "on" if searched else True,
         "min_level": _level("min_level"), "max_level": _level("max_level"),
         "after_members": to_int(a.get("after_members")), "after_name": a.get("after_name") or ""}
    rows = query(T()["R1"], f)
    page = max(to_int(a.get("page")) or 1, 1)
    first = {"sport_id": f["sport_id"], "city": f["city"], "district": f["district"],
             "recruiting": "on" if f["recruiting_only"] else None,
             "min_level": f["min_level"], "max_level": f["max_level"]}
    following = {**first, "page": page + 1, "after_members": rows[19]["active_members"],
                 "after_name": rows[19]["name"]} if len(rows) > 20 else None
    return render_template("teams/search.html", rows=rows[:20], f=f, page=page,
                           first=first, following=following,
                           sports=query(SPORTS_SQL), places=query(PLACES_SQL),
                           admin=is_admin())


@bp.get("/teams/for-me")
def for_me():
    """Q-10: recruiting teams ranked by how close their average level is to
    mine, then by whether they miss my preferred position (FR-22)."""
    my_sports = query(MY_SPORTS_SQL, {"me": me_id()})
    sport = next((s for s in my_sports if s["sport_id"] == to_int(request.args.get("sport_id"))),
                 my_sports[0] if my_sports else None)
    city = request.args.get("city") or None
    rows = query(Q()["Q-10"], {"user_id": me_id(), "sport_id": sport["sport_id"],
                               "city": city}) if sport else []
    return render_template("teams/for_me.html", rows=rows, sport=sport, my_sports=my_sports,
                           city=city, cities=sorted({p["city"] for p in query(PLACES_SQL)}))


def _team_page(team_id, form=None, errors=None):
    """R2 details, R3 active and R3b former members, R4 pending requests (captain only),
    Q-11 recent matches together. form/errors: a refused settings form."""
    p = {"team_id": team_id, "me": me_id()}
    team = query_one(T()["R2"], p)
    if team is None:
        abort(404)
    mine = query_one(MY_STATUS_SQL, p)
    return render_template(
        "teams/team.html", team=team, form=form or team, errors=errors or {},
        members=query(T()["R3"], p),
        former=query(T()["R3b"], p),
        pending=query(T()["R4"], p),
        activity=query(Q()["Q-11"], p),
        my_status=mine["status"] if mine else None, join_closed=_join_closed(team_id),
        is_captain=team["captain_id"] == p["me"], admin=is_admin(),
    )


@bp.get("/teams/<int:team_id>")
def team_page(team_id):
    """Team page with members, requests and recent activity (FR-21, FR-24)."""
    return _team_page(team_id)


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
    errors = {}
    if request.method == "POST":
        form = _team_form()
        errors = _form_errors(form)
        if not errors:
            try:
                rows = execute(T()["C1"], {"me": me_id(), **form})
            except psycopg.errors.UniqueViolation:
                errors["name"] = NAME_TAKEN
            except psycopg.Error as err:
                flash_db_error(err)
            else:
                if rows:
                    flash("Team created. You are its captain.", "ok")
                    return _back(rows[0]["team_id"])
                errors["sport_id"] = "Add this sport to My sports first."
    return render_template("teams/new.html", form=form, errors=errors, sports=query(SPORTS_SQL))


# ---------------------------------------------------------------- player actions

@bp.post("/teams/<int:team_id>/join")
def request_join(team_id):
    """U2: request to join (FR-22)."""
    closed = _join_closed(team_id)
    _write("U2", team_id=team_id, ok="Join request sent to the captain.",
           refused=closed or "Request not sent. Please try again.")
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

    def work(conn):
        locked = conn.execute(T()["U3a"], p).fetchone()
        return locked, conn.execute(T()["U3b"], p).fetchall() if locked else []

    try:
        locked, rows = run_transaction(work)
    except psycopg.Error as err:
        flash_db_error(err)
    else:
        flash_result(rows, "Request approved, the player is now a member.",
                     "Not approved: the team is full, or the request is no "
                     "longer pending or older than 14 days."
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
    """U7: give the captaincy to another active member; a system message
    in the team room tells the members (FR-26)."""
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
    errors = _form_errors(form)
    if not errors:
        try:
            rows = execute(T()["U1"], {"me": me_id(), "team_id": team_id, **form})
        except psycopg.errors.UniqueViolation:
            errors["name"] = NAME_TAKEN
        except psycopg.Error as err:
            flash_db_error(err)
        else:
            flash_result(rows, "Team updated.",
                         "Not saved: only the captain can edit, and the maximum "
                         "cannot be lower than the current number of members.")
            if rows:
                return _back(team_id)
    return _team_page(team_id, form, errors)


@bp.post("/teams/<int:team_id>/delete")
def delete(team_id):
    """D2: delete the team (captain, or an admin); memberships and room
    messages go by ON DELETE CASCADE."""
    rows = _write("D2", team_id=team_id, ok="Team deleted.",
                  refused="Only the captain or an admin can delete the team.")
    if rows:
        return redirect(url_for("teams.search" if is_admin() else "teams.my_teams"))
    return _back(team_id)


# ---------------------------------------------------------------- FR-30

def expire_requests():
    """U8: requests older than 14 days become 'expired' (BR-22)."""
    return len(execute(T()["U8"]))


@bp.post("/teams/expire-requests")
def run_expiry():
    """U8 run by an admin."""
    if not is_admin():
        abort(403)
    flash(f"{expire_requests()} join request(s) older than 14 days expired.", "ok")
    return redirect(url_for("teams.search"))


@bp.cli.command("expire-requests")
def expire_command():
    """U8 for a scheduler: flask --app app teams expire-requests"""
    print(f"{expire_requests()} join request(s) expired.")


def leave_all_teams(conn, user_id):
    """U9a-U9d: hand over or delete the user's teams, end the memberships and
    cancel open requests (FR-30). The account deletion (FR-04) calls this
    inside its own transaction before it anonymizes the account."""
    for tag in ("U9a", "U9b", "U9c", "U9d"):
        conn.execute(T()[tag], {"me": user_id})
