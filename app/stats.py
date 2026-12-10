"""Player statistics (FR-19): my record per sport (Q-08) and the
reliability leaderboard of a sport (Q-09).

Both queries are the complex queries Q-08 and Q-09 of
db/complex_queries_m2.sql, loaded by their -- @TAG and run unchanged
(raw SQL, bound parameters). Q-08 reads the view v_player_stats.
"""
from flask import Blueprint, render_template, request

from .db import query
from .helpers import me_id, to_int
from .sql import load

bp = Blueprint("stats", __name__)

SPORTS_SQL = "SELECT sport_id, name FROM sports WHERE is_active ORDER BY sport_id"


def Q():
    return load("../complex_queries_m2.sql")


@bp.get("/me/stats")
def my_stats():
    """Q-08: my statistics per sport; Q-09: leaderboard of the chosen sport."""
    sports = query(SPORTS_SQL)
    sport_id = to_int(request.args.get("sport_id"))
    if sport_id not in {s["sport_id"] for s in sports}:
        sport_id = sports[0]["sport_id"]
    return render_template(
        "play/my_stats.html",
        stats=query(Q()["Q-08"], {"user_id": me_id()}),
        leaders=query(Q()["Q-09"], {"sport_id": sport_id}),
        sports=sports, sport_id=sport_id,
    )
