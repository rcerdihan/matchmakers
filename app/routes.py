"""Pages for the TA demo: database status and the open match finder."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, render_template, request
from werkzeug.security import generate_password_hash

from .db import query, query_one

bp = Blueprint("main", __name__)

TABLE_COUNTS_SQL = """
SELECT table_name, row_count FROM (
          SELECT 1 AS ord, 'users' AS table_name, COUNT(*) AS row_count FROM users
UNION ALL SELECT 2,  'player_profiles',       COUNT(*) FROM player_profiles
UNION ALL SELECT 3,  'password_reset_tokens', COUNT(*) FROM password_reset_tokens
UNION ALL SELECT 4,  'sports',                COUNT(*) FROM sports
UNION ALL SELECT 5,  'positions',             COUNT(*) FROM positions
UNION ALL SELECT 6,  'messages',              COUNT(*) FROM messages
UNION ALL SELECT 7,  'venues',                COUNT(*) FROM venues
UNION ALL SELECT 8,  'courts',                COUNT(*) FROM courts
UNION ALL SELECT 9,  'matches',               COUNT(*) FROM matches
UNION ALL SELECT 10, 'match_participants',    COUNT(*) FROM match_participants
UNION ALL SELECT 11, 'player_sports',         COUNT(*) FROM player_sports
UNION ALL SELECT 12, 'teams',                 COUNT(*) FROM teams
UNION ALL SELECT 13, 'team_members',          COUNT(*) FROM team_members
) t
ORDER BY ord
"""

# Open match finder (FR-12): upcoming matches with free spots, built on the
# v_open_matches view. Optional filters are passed as NULL.
OPEN_MATCHES_SQL = """
SELECT match_id, title, sport_name, venue_name, court_name, district,
       starts_at, ends_at, fee_per_player, free_spots, capacity,
       min_skill, max_skill, is_indoor
FROM v_open_matches
WHERE free_spots > 0
  AND (%(sport_id)s::smallint IS NULL OR sport_id = %(sport_id)s::smallint)
  AND (%(district)s::varchar  IS NULL OR district = %(district)s::varchar)
ORDER BY starts_at, match_id
LIMIT 50
"""


def _optional_int(value):
    return int(value) if value and value.isdigit() else None


@bp.route("/")
def index():
    info = query_one(
        "SELECT current_user AS db_user, current_database() AS db_name, "
        "current_setting('server_version') AS version, now() AS server_time"
    )
    counts = query(TABLE_COUNTS_SQL)
    return render_template("index.html", info=info, counts=counts)


@bp.route("/matches")
def matches():
    sport_id = _optional_int(request.args.get("sport_id"))
    district = request.args.get("district") or None

    sports = query("SELECT sport_id, name FROM sports WHERE is_active ORDER BY name")
    districts = query(
        "SELECT DISTINCT district FROM venues "
        "WHERE is_active AND city = 'İstanbul' ORDER BY district"
    )
    rows = query(OPEN_MATCHES_SQL, {"sport_id": sport_id, "district": district})
    return render_template(
        "matches.html",
        rows=rows, sports=sports, districts=districts,
        sport_id=sport_id, district=district,
    )
