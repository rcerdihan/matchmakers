"""Venues, courts and matches (Ramazan Keskin): FR-10, FR-11, FR-13, FR-14,
FR-29, FR-31.

Admins also review venues: verify, edit, deactivate, merge duplicates and
manage courts (/admin/venues, BR-27).

Every statement comes from db/crud/venues_matches_crud.sql (loaded by its
-- @TAG). The current user is passed as %(user_id)s and the SQL itself
checks that the user may do the action (organizer, active court, own
level, ...). 0 returned rows = refused; constraint errors raised by the
DBMS (booked court slot, capacity, unique names) are shown as messages.
The open match finder (/matches) and the match page with join / leave are
in routes.py and participation.py.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from time import perf_counter

import psycopg
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .db import execute, query, query_one
from .helpers import current_user, flash_result, is_admin, me_id, to_int
from .sql import load

bp = Blueprint("venues", __name__)


# NFR-04 (b): server response time of every request, from the moment Flask
# receives it until the response is ready. It is sent back in the standard
# Server-Timing header (visible in the browser's network tab) and read by
# tools/nfr04_load_test.py; requests slower than 300 ms are logged.
@bp.before_app_request
def _start_timer():
    g.request_started = perf_counter()


@bp.after_app_request
def _server_timing(response):
    started = g.pop("request_started", None)
    if started is not None:
        ms = (perf_counter() - started) * 1000
        response.headers["Server-Timing"] = f"app;dur={ms:.1f}"
        if ms > 300:
            current_app.logger.warning("slow request (NFR-04): %s %s %.0f ms", request.method, request.path, ms)
    return response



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
       s.sport_id, s.name AS sport, s.default_team_size, s.is_active AS sport_active,
       v.venue_id, v.name AS venue, v.district, v.is_active AS venue_active,
       ps.skill_level AS my_level
FROM courts c
JOIN sports s ON s.sport_id = c.sport_id
JOIN venues v ON v.venue_id = c.venue_id
LEFT JOIN player_sports ps ON ps.user_id = %(user_id)s AND ps.sport_id = c.sport_id
WHERE c.court_id = %(court_id)s
"""
SAME_SPORT_COURTS_SQL = """
SELECT court_id, name FROM courts
WHERE venue_id = %(venue_id)s AND sport_id = %(sport_id)s
  AND (is_active OR court_id = %(court_id)s)
ORDER BY name
"""
PARTICIPANTS_SQL = """
SELECT mp.user_id, pp.first_name || ' ' || pp.last_name AS player
FROM match_participants mp
JOIN player_profiles pp ON pp.user_id = mp.user_id
WHERE mp.match_id = %(match_id)s AND mp.status = 'confirmed' AND mp.user_id <> %(user_id)s
ORDER BY mp.joined_at
"""
CLASH_SQL = """
SELECT om.title, om.starts_at, om.ends_at
FROM match_participants o
JOIN matches om ON om.match_id = o.match_id
WHERE o.user_id = %(user_id)s AND o.status = 'confirmed' AND om.status = 'scheduled'
  AND om.match_id <> %(match_id)s
  AND tstzrange(om.starts_at, om.ends_at, '[)')
   && tstzrange(%(starts_at)s::timestamptz,
                %(starts_at)s::timestamptz + make_interval(mins => %(duration_min)s::int), '[)')
LIMIT 1
"""
MY_SPORTS_SQL = """
SELECT ps.sport_id, s.name, ps.skill_level
FROM player_sports ps JOIN sports s ON s.sport_id = ps.sport_id
WHERE ps.user_id = %(user_id)s AND s.is_active
ORDER BY s.sport_id
"""
# What the user reads when PostgreSQL rejects a change (the UI never shows
# table or constraint names; the constraint itself still does the checking).
FRIENDLY_ERRORS = {
    "matches_court_no_overlap": "This court is already booked at that time. Choose another time or another court.",
    "venues_name_uq": "A venue with this name already exists in this district. Use that venue or choose another name.",
    "courts_name_uq": "This venue already has a court with this name.",
    "venues_osm_uq": "This OpenStreetMap place is already in the list.",
    "venues_coords_chk": "Enter both latitude and longitude, or leave both empty.",
    "venues_lat_chk": "The latitude must be between -90 and 90.",
    "venues_lon_chk": "The longitude must be between -180 and 180.",
    "matches_capacity_chk": "A match needs between 2 and 30 players.",
    "matches_time_chk": "A match lasts between 30 minutes and 6 hours.",
    "matches_skill_chk": "Choose a level range between 1 and 5 with the lower level first.",
    "matches_skill_pair_chk": "Choose both ends of the level range, or neither.",
    "matches_cost_chk": "The court cost must be between 0 and 50,000 TL.",
    "matches_count_chk": "The capacity cannot be lower than the number of players who already joined.",
    "matches_score_chk": "Scores cannot be negative.",
    "matches_organizer_fk": "The organizer has to be a player of the match.",
    "matches_court_id_fkey": "This court cannot be removed because matches were played on it.",
    "courts_venue_id_fkey": "This venue no longer exists.",
    "courts_sport_id_fkey": "This sport is not available.",
}


def _db_error(err):
    """Flash a readable message for a change PostgreSQL rejected."""
    name = getattr(err.diag, "constraint_name", None)
    if name in FRIENDLY_ERRORS:
        msg = FRIENDLY_ERRORS[name]
    elif isinstance(err, psycopg.errors.RaiseException):      # trigger messages are written for users
        msg = (err.diag.message_primary or "This change is not allowed.").rstrip(".") + "."
    elif isinstance(err, psycopg.errors.ExclusionViolation):
        msg = FRIENDLY_ERRORS["matches_court_no_overlap"]
    elif isinstance(err, psycopg.errors.UniqueViolation):
        msg = "This already exists."
    else:
        msg = "This change could not be saved because it breaks one of the app's rules."
    flash(msg, "error")


HAS_PROFILE_SQL = "SELECT 1 FROM player_profiles WHERE user_id = %(user_id)s"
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


def _coord(value):
    """Latitude / longitude: '40,99' (decimal comma) is read as 40.99."""
    return _decimal((value or "").strip().replace(",", "."))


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


@bp.get("/venues/prices")
def court_prices():
    """Q-07 complex query: median / min / max hourly price of each court in the
    last 180 days next to the stored reference price (FR-10, BR-19, NFR-12)."""
    a = request.args
    params = {"city": "İstanbul", "district": a.get("district") or None,
              "sport_id": to_int(a.get("sport_id")),
              "indoor": {"indoor": True, "outdoor": False}.get(a.get("indoor"))}
    rows = query(Q()["Q-07"], params)
    stale = sum(1 for r in rows if r["stored_reference_price"] != r["median_hourly_price"])
    return render_template("venues/prices.html", rows=rows[:100], total=len(rows), stale=stale,
                           f=params, indoor=a.get("indoor") or "", admin=is_admin(),
                           sports=query(SPORTS_SQL), places=query(PLACES_SQL))


@bp.post("/venues/prices/refresh")
def run_maintenance():
    """J-M-1 run by an admin: mark overdue matches unreported, expire old team
    requests, delete expired reset tokens and refresh the reference prices (NFR-12). The scheduler runs the same statement with
    'flask --app app venues maintenance'."""
    if not is_admin():
        abort(403)
    r = execute(V()["J-M-1"], {})[0]
    flash(f"Maintenance done: {r['matches_marked_unreported']} overdue match(es) marked unreported, "
          f"{r['requests_expired']} old team request(s) expired, {r['tokens_deleted']} expired reset "
          f"link(s) removed, {r['court_prices_updated']} court reference price(s) updated.", "ok")
    return redirect(url_for("venues.court_prices", **request.args))


@bp.cli.command("maintenance")
def maintenance_command():
    """NFR-12 maintenance job for a scheduler (cron / Windows Task Scheduler):
    flask --app app venues maintenance"""
    r = execute(V()["J-M-1"], {})[0]
    print(f"{r['matches_marked_unreported']} match(es) marked unreported, "
          f"{r['requests_expired']} team request(s) expired, {r['tokens_deleted']} expired token(s) deleted, "
          f"{r['court_prices_updated']} court reference price(s) updated.")


@bp.get("/venues/<int:venue_id>")
def venue_page(venue_id):
    """R-V-2 venue + R-C-1 its courts, with the add-court form (FR-10, FR-31)."""
    venue = query_one(V()["R-V-2"], {"venue_id": venue_id})
    if venue is None:
        abort(404)
    return render_template("venues/venue.html", v=venue,
                           courts=query(V()["R-C-1"], {"venue_id": venue_id}),
                           sports=query(SPORTS_SQL), admin=is_admin(),
                           horizon=(datetime.now(ISTANBUL).date() + timedelta(days=365)).isoformat())


def _venue_form():
    f = request.form
    city, _, district = (f.get("place") or "").partition("|")
    return {"name": _text("name", 100) or "", "city": city or None, "district": district or None,
            "address": _text("address", 255),
            "latitude": _coord(f.get("latitude")), "longitude": _coord(f.get("longitude")),
            "sport_id": to_int(f.get("sport_id")), "court_name": _text("court_name", 60) or "",
            "is_indoor": f.get("is_indoor") == "on"}


def _venue_refusal(user_id):
    """C-V-1 returned 0 rows: tell which FR-31 rule failed."""
    if query_one(HAS_PROFILE_SQL, {"user_id": user_id}) is None:
        return "only players and admins can add venues."
    return "you can add at most 5 venues in 24 hours."


@bp.route("/venues/new", methods=["GET", "POST"])
def new_venue():
    """R-V-3 similar venues, then C-V-1 venue + first court (FR-31)."""
    form, similar = {"place": "İstanbul|Kadıköy", "court_name": "Saha 1"}, []
    if request.method == "POST":
        p = {"user_id": me_id(), **_venue_form()}
        form = {**request.form}
        if not (p["name"] and p["city"] and p["court_name"] and p["sport_id"]):
            flash("Name, district, sport and court name are required.", "error")
        else:
            similar = query(V()["R-V-3"], p)
            if similar and request.form.get("confirm") != "on":
                flash("Similar venues already exist in this district. Use one of them, "
                      "or tick 'Add anyway'.", "error")
            else:
                try:
                    rows = execute(V()["C-V-1"], p)
                except psycopg.Error as err:
                    _db_error(err)
                else:
                    ok = ("Venue added and verified." if rows and rows[0]["status"] == "verified"
                          else "Venue added (unverified until an admin checks it).")
                    if flash_result(rows, ok,
                                    "Not added: " + _venue_refusal(p["user_id"])):
                        return redirect(url_for("venues.venue_page", venue_id=rows[0]["venue_id"]))
    return render_template("venues/new.html", form=form, similar=similar,
                           sports=query(SPORTS_SQL), places=query(PLACES_SQL))


@bp.post("/venues/<int:venue_id>/courts")
def add_court(venue_id):
    """C-C-1: add a missing court to a venue (FR-31)."""
    p = {"user_id": me_id(), "venue_id": venue_id, "sport_id": to_int(request.form.get("sport_id")),
         "court_name": _text("court_name", 60) or "", "is_indoor": request.form.get("is_indoor") == "on"}
    if not p["court_name"] or not p["sport_id"]:
        flash("Not added: the court needs a name and a sport.", "error")
        return redirect(url_for("venues.venue_page", venue_id=venue_id))
    try:
        rows = execute(V()["C-C-1"], p)
    except psycopg.Error as err:
        _db_error(err)
    else:
        flash_result(rows, f"Court '{p['court_name']}' added.",
                     "Not added: the venue is inactive or merged.")
    return redirect(url_for("venues.venue_page", venue_id=venue_id))


# ---------------------------------------------------------------- admin: venues & courts
# Only admins see these pages (403 for everybody else). The page check is
# for the user interface; every statement checks the admin role again in
# its own WHERE clause (NFR-02), so a forged POST by a player changes nothing.

def _admin_only():
    if not is_admin():
        abort(403)


def _admin_write(tag, ok, refused, **params):
    _admin_only()
    try:
        rows = execute(V()[tag], {"user_id": me_id(), **params})
    except psycopg.Error as err:
        _db_error(err)
        return []
    return flash_result(rows, ok, refused)


def _back(venue_id):
    target = request.form.get("next")
    if target == "admin":
        return redirect(url_for("venues.admin_venues", show=request.form.get("show") or "unverified"))
    return redirect(url_for("venues.venue_page", venue_id=venue_id))


@bp.get("/admin/venues")
def admin_venues():
    """R-V-4: venue review list for admins - unverified, inactive or all (BR-27)."""
    _admin_only()
    show = request.args.get("show") if request.args.get("show") in ("unverified", "inactive", "all") else "unverified"
    q = (request.args.get("q") or "").strip() or None
    return render_template("venues/admin.html", rows=query(V()["R-V-4"], {"show": show, "q": q}),
                           show=show, q=q or "")


@bp.post("/admin/venues/<int:venue_id>/verify")
def verify_venue(venue_id):
    """U-V-1: mark a player-added venue as verified (BR-27)."""
    _admin_write("U-V-1", "Venue verified.", "Not verified: it is already verified or merged.",
                 venue_id=venue_id)
    return _back(venue_id)


@bp.post("/admin/venues/<int:venue_id>/active")
def set_venue_active(venue_id):
    """U-V-3: deactivate / reactivate a venue (FR-10)."""
    active = request.form.get("is_active") == "true"
    _admin_write("U-V-3", "Venue reactivated." if active else "Venue deactivated: hidden from search, no new matches.",
                 "Not changed: a merged venue stays inactive.", venue_id=venue_id, is_active=active)
    return _back(venue_id)


@bp.route("/admin/venues/<int:venue_id>/edit", methods=["GET", "POST"])
def edit_venue(venue_id):
    """R-V-2 + U-V-2: correct a venue; R-V-3 lists merge candidates; U-V-4 merges (BR-27)."""
    _admin_only()
    v = query_one(V()["R-V-2"], {"venue_id": venue_id})
    if v is None:
        abort(404)
    form = dict(v)
    if request.method == "POST":
        f = request.form
        p = {"venue_id": venue_id, "name": _text("name", 100) or "", "district": _text("district", 50) or "",
             "address": _text("address", 255),
             "latitude": _decimal(f.get("latitude")), "longitude": _decimal(f.get("longitude"))}
        form = {**form, **p}
        if not (p["name"] and p["district"]):
            flash("Name and district are required.", "error")
        elif _admin_write("U-V-2", "Venue updated.", "Not changed: a merged venue cannot be edited.", **p):
            return redirect(url_for("venues.venue_page", venue_id=venue_id))
    candidates = [c for c in query(V()["R-V-3"], {"city": v["city"], "district": v["district"], "name": v["name"]})
                  if c["venue_id"] != venue_id]
    return render_template("venues/edit_venue.html", v=v, form=form, candidates=candidates,
                           courts=query(V()["R-C-1"], {"venue_id": venue_id}),
                           places=query(PLACES_SQL))


@bp.post("/admin/venues/<int:venue_id>/merge")
def merge_venue(venue_id):
    """U-V-4: merge this duplicate into the venue that is kept (BR-27)."""
    target_id = to_int(request.form.get("target_id"))
    rows = _admin_write("U-V-4", "Venues merged.",
                        "Not merged: both venues must be active, not merged, different and in the same city.",
                        venue_id=venue_id, target_id=target_id)
    if rows:
        flash(f"{rows[0]['moved_courts']} court(s) moved; the duplicate is now inactive.", "ok")
        return redirect(url_for("venues.venue_page", venue_id=target_id))
    return redirect(url_for("venues.edit_venue", venue_id=venue_id))


@bp.post("/admin/venues/<int:venue_id>/delete")
def delete_venue(venue_id):
    """D-V-1: delete a venue that never hosted a match; its courts go with it (FR-10)."""
    rows = _admin_write("D-V-1", "Venue deleted with its courts.",
                        "Not deleted: matches were played at this venue or another venue was merged "
                        "into it. Deactivate it instead.", venue_id=venue_id)
    if rows:
        return redirect(url_for("venues.admin_venues", show=request.form.get("show") or "all"))
    return redirect(url_for("venues.edit_venue", venue_id=venue_id))


@bp.post("/admin/courts/<int:court_id>/active")
def set_court_active(court_id):
    """U-C-1: deactivate / reactivate a court (FR-10)."""
    active = request.form.get("is_active") == "true"
    _admin_write("U-C-1", "Court reactivated." if active else "Court deactivated: no new matches on it.",
                 "Not changed.", court_id=court_id, is_active=active)
    return _back(to_int(request.form.get("venue_id")))


@bp.post("/admin/courts/<int:court_id>/delete")
def delete_court(court_id):
    """D-C-1: delete a court that never hosted a match (FR-10)."""
    _admin_write("D-C-1", "Court deleted.",
                 "Not deleted: the court has matches. Deactivate it instead.", court_id=court_id)
    return _back(to_int(request.form.get("venue_id")))


# ---------------------------------------------------------------- matches

def _match_form():
    f = request.form
    lo, hi = to_int(f.get("min_skill")), to_int(f.get("max_skill"))
    if lo is None and hi is None:          # no range: any level
        pass
    elif lo is None or hi is None:         # one end given: open to the other side
        lo, hi = lo or 1, hi or 5
    return {"title": _text("title", 100) or "", "description": _text("description", 1000),
            "starts_at": _local_dt(f.get("starts_at")), "duration_min": to_int(f.get("duration_min")),
            "capacity": to_int(f.get("capacity")), "court_cost": _decimal(f.get("court_cost")),
            "min_skill": lo, "max_skill": hi}


def _create_refusal(court, p):
    """C-M-1 returned 0 rows: find which FR-11 / BR-11 rule failed."""
    if not court["is_active"] or not court["venue_active"]:
        return "this court is not active."
    if not court["sport_active"]:
        return f"{court['sport']} is not offered at the moment."
    if court["my_level"] is None:
        return f"{court['sport']} is not in your profile (add it in My sports)."
    if p["starts_at"] <= datetime.now(ISTANBUL).replace(tzinfo=None):
        return "the start time must be in the future."
    if p["min_skill"] is not None and not p["min_skill"] <= court["my_level"] <= p["max_skill"]:
        return (f"the skill range {p['min_skill']}–{p['max_skill']} must include "
                f"your own level ({court['my_level']}).")
    clash = query_one(CLASH_SQL, {**p, "match_id": 0})
    if clash:
        return (f"you already play '{clash['title']}' at that time "
                f"({clash['starts_at']:%d.%m %H:%M}–{clash['ends_at']:%H:%M}).")
    return "the match could not be created with these details."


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
                _db_error(err)
            else:
                if rows:
                    m = rows[0]
                    flash(f"Match created. Fee per player: "
                          f"{m['fee_per_player']:.0f} TL.", "ok")
                    return redirect(url_for("play.match_page", match_id=m["match_id"]))
                flash("Not created: " + _create_refusal(court, p), "error")
    return render_template("organize/new_match.html", c=court, form=form, durations=DURATIONS)


def _date(value, default):
    try:
        return date.fromisoformat(value) if value else default
    except ValueError:
        return default


@bp.get("/matches/find")
def find_matches():
    """Q-05 complex query: the open match finder with all FR-12 filters and
    keyset pagination (NFR-04): 'Next 20' passes the (starts_at, match_id) of
    the last row, and the query continues after it instead of using OFFSET."""
    a = request.args
    searched = a.get("searched") == "1"            # first visit: both boxes ticked
    my_sports = query(MY_SPORTS_SQL, {"user_id": me_id()})
    sports = query(SPORTS_SQL)
    sport_id = to_int(a.get("sport_id")) or (my_sports or sports)[0]["sport_id"]
    my_level = next((s["skill_level"] for s in my_sports if s["sport_id"] == sport_id), None)
    today = datetime.now(ISTANBUL).date()
    last_day = today + timedelta(days=730)          # finder dates stay within two years
    date_from = min(max(_date(a.get("from"), today), today), last_day)
    date_to = min(max(_date(a.get("to"), today + timedelta(days=14)), today), last_day)
    if date_to < date_from:
        flash("The end date is before the start date; showing one day.", "error")
        date_to = date_from
    fits_me = a.get("fits") == "on" if searched else True
    if current_user() is None:                     # a guest types the level instead
        my_level = to_int(a.get("level"))
        my_level, fits_me = my_level if my_level in range(1, 6) else None, True
    free_only = a.get("free") == "on" if searched else True
    venue_id = to_int(a.get("venue_id"))
    venue = query_one(V()["R-V-2"], {"venue_id": venue_id}) if venue_id else None
    params = {
        "user_id": me_id(), "sport_id": sport_id, "city": venue["city"] if venue else "İstanbul",
        "district": a.get("district") or None, "venue_id": to_int(a.get("venue_id")),
        "date_from": datetime.combine(date_from, datetime.min.time()),
        "date_to": datetime.combine(date_to + timedelta(days=1), datetime.min.time()),
        "level": my_level if fits_me else None, "max_fee": _decimal(a.get("max_fee")),
        "free_only": free_only,
        "after_starts_at": a.get("after_s") or "-infinity", "after_match_id": to_int(a.get("after_id")) or 0,
    }
    rows = query(Q()["Q-05"], params)
    page = to_int(a.get("page")) or 1
    base = {"searched": "1", "sport_id": sport_id, "district": params["district"] or "",
            "venue_id": params["venue_id"] or "", "from": date_from.isoformat(), "to": date_to.isoformat(),
            "max_fee": a.get("max_fee") or "", "level": a.get("level") or "", "fits": "on" if fits_me else "", "free": "on" if free_only else ""}
    next_args = ({**base, "page": page + 1, "after_s": rows[-1]["starts_at"].isoformat(),
                  "after_id": rows[-1]["match_id"]} if len(rows) == 20 else None)
    return render_template("venues/find.html", rows=rows, f=base, page=page, next_args=next_args,
                           first_args=base, my_level=my_level, venue=venue,
                           sports=sports, my_sport_ids={s["sport_id"] for s in my_sports},
                           places=query(PLACES_SQL))


@bp.get("/me/organized")
def my_organized():
    """R-M-1: matches I organize, with edit / cancel / delete / result actions."""
    return render_template("organize/my_organized.html",
                           rows=query(V()["R-M-1"], {"user_id": me_id()}),
                           now=datetime.now(timezone.utc))


def _organizer_write(tag, ok, refused, **params):
    try:
        rows = execute(V()[tag], {"user_id": me_id(), **params})
    except psycopg.Error as err:
        _db_error(err)
        return []
    return flash_result(rows, ok, refused)


@bp.route("/matches/<int:match_id>/edit", methods=["GET", "POST"])
def edit_match(match_id):
    """R-M-2 + U-M-1: edit an upcoming match under the BR-17 rules (FR-13)."""
    p = {"match_id": match_id, "user_id": me_id()}
    m = query_one(V()["R-M-2"], p)
    if m is None:
        abort(404)      # not a match of mine
    if request.method == "POST":
        params = {**p, "court_id": to_int(request.form.get("court_id")) or m["court_id"], **_match_form()}
        if not (params["title"] and params["starts_at"] and params["duration_min"]
                and params["capacity"] and params["court_cost"] is not None):
            flash("Title, start, duration, capacity and court cost are required.", "error")
        elif _organizer_write(
                "U-M-1", "Match updated.",
                "Not changed. Once another player has joined, court, time, capacity and cost "
                "are fixed and the level range can only be widened; the range must "
                "include your level, and the new time must not clash with your other matches.",
                **params):
            return redirect(url_for("venues.my_organized"))
        m = query_one(V()["R-M-2"], p)
    return render_template(
        "organize/edit_match.html", m=m, durations=DURATIONS,
        courts=query(SAME_SPORT_COURTS_SQL, m), participants=query(PARTICIPANTS_SQL, p))


@bp.post("/matches/<int:match_id>/cancel")
def cancel_match(match_id):
    """U-M-2: the organizer or an admin cancels an upcoming match; a system
    message goes to the room (FR-13)."""
    _organizer_write("U-M-2", "Match cancelled; the court slot is free again.",
                     "Not cancelled: only the organizer or an admin can cancel a match before it starts.",
                     match_id=match_id)
    return _back_to_matches()


@bp.post("/matches/<int:match_id>/delete")
def delete_match(match_id):
    """D-M-1: the organizer deletes a match nobody else joined; an admin any
    scheduled or cancelled match (FR-13)."""
    _organizer_write("D-M-1", "Match deleted.",
                     "Not deleted: other players have joined (cancel the match instead), "
                     "or the match was already played.",
                     match_id=match_id)
    return _back_to_matches()


@bp.post("/matches/<int:match_id>/result")
def record_result(match_id):
    """U-M-3: the organizer records or corrects the score inside the 72-hour
    window; an admin at any time after the end (FR-14)."""
    score_a, score_b = to_int(request.form.get("score_a")), to_int(request.form.get("score_b"))
    if score_a is None or score_b is None or score_a < 0 or score_b < 0:
        flash("Not saved: enter both scores (0 or more).", "error")
        return _back_to_matches()
    _organizer_write("U-M-3", "Result saved; the match is completed.",
                     "Not saved: the result can be recorded only between the end of the "
                     "match and 72 hours later.",
                     match_id=match_id, score_a=score_a, score_b=score_b)
    return _back_to_matches()


def _back_to_matches():
    if request.form.get("next") == "admin":
        return redirect(url_for("venues.admin_matches", show=request.form.get("show") or "upcoming",
                                q=request.form.get("q") or None))
    return redirect(url_for("venues.my_organized"))


@bp.get("/admin/matches")
def admin_matches():
    """R-M-3: admin match management - cancel or delete any upcoming match,
    record or correct results after the end (FR-13, FR-14)."""
    _admin_only()
    show = request.args.get("show") if request.args.get("show") in ("upcoming", "past", "cancelled") else "upcoming"
    q = (request.args.get("q") or "").strip() or None
    return render_template("venues/admin_matches.html", rows=query(V()["R-M-3"], {"show": show, "q": q}),
                           show=show, q=q or "")


@bp.post("/matches/<int:match_id>/transfer")
def transfer_match(match_id):
    """U-M-4: hand the organizer role to another confirmed participant (FR-29)."""
    if _organizer_write("U-M-4", "You handed over the organizer role.",
                        "Not transferred: choose a confirmed participant of an upcoming match.",
                        match_id=match_id,
                        new_organizer_id=to_int(request.form.get("new_organizer_id"))):
        return redirect(url_for("play.match_page", match_id=match_id))
    return redirect(url_for("venues.edit_match", match_id=match_id))
