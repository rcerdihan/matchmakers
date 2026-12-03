"""Demo of the raw SQL CRUD for venues, courts and matches (Ramazan Keskin).

Runs the statements of venues_matches_crud.sql through psycopg with bound
parameters, connected as the least-privilege application role mm_app
(the same way the Flask app does). Everything happens in one transaction
that is ROLLED BACK at the end, so the demo can be repeated any number of
times without changing the seed data. Rejected statements are wrapped in
savepoints to show the error raised by the DBMS.

    python db/crud/venues_matches_crud_demo.py
"""
import os
import re
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

DSN = os.environ.get("DATABASE_URL", "postgresql://mm_app:change-me@localhost:5432/matchmakers")
HERE = Path(__file__).resolve().parent


def load_statements(path):
    """Return {tag: sql} for every '-- @TAG' block of the SQL file."""
    stmts, tag, buf = {}, None, []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"--\s*@(\S+)", line)
        if m:
            tag, buf = m.group(1), []
            continue
        if tag is None or line.lstrip().startswith("--"):
            continue
        buf.append(line)
        if line.rstrip().endswith(";"):
            stmts[tag] = "\n".join(buf).strip().rstrip(";")
            tag = None
    return stmts


def show(title, rows):
    print(f"\n=== {title}")
    if not rows:
        print("  (0 rows)")
    for r in rows:
        print("  " + ", ".join(f"{k}={v}" for k, v in r.items()))


def main():
    sql = load_statements(HERE / "venues_matches_crud.sql")
    with psycopg.connect(DSN, row_factory=dict_row,
                         options="-c TimeZone=Europe/Istanbul") as conn:
        cur = conn.cursor()
        print("connected as", cur.execute("SELECT current_user AS u").fetchone()["u"])

        def rejected(title, tag, params):
            """Run a statement that the DBMS must reject; show the constraint."""
            cur.execute("SAVEPOINT demo")
            try:
                cur.execute(sql[tag], params)
            except psycopg.Error as e:
                print(f"\n=== {title}\n  rejected by the DBMS: {type(e).__name__} "
                      f"({e.diag.constraint_name or e.diag.message_primary})")
            else:
                print(f"\n=== {title}\n  !! was not rejected")
            cur.execute("ROLLBACK TO SAVEPOINT demo")

        ids = cur.execute(
            """SELECT (SELECT user_id FROM users WHERE email = 'demo@matchmakers.test') AS me,
                      (SELECT sport_id FROM sports WHERE name = 'Football')            AS football"""
        ).fetchone()
        me, football = ids["me"], ids["football"]

        def free_evening(user_id, after_days):
            """First 20:00 local start, from `after_days` days on, with the
            player free from 19:00 to 23:00."""
            return cur.execute(
                """SELECT (date_trunc('day', now()) + d * INTERVAL '1 day' + INTERVAL '20 hours')::timestamp AS t
                     FROM generate_series(%(after)s::int, 30) AS d
                    WHERE NOT EXISTS (
                          SELECT 1 FROM match_participants mp JOIN matches m ON m.match_id = mp.match_id
                           WHERE mp.user_id = %(u)s AND mp.status = 'confirmed' AND m.status = 'scheduled'
                             AND tstzrange(m.starts_at, m.ends_at, '[)') && tstzrange(
                                 date_trunc('day', now()) + d * INTERVAL '1 day' + INTERVAL '19 hours',
                                 date_trunc('day', now()) + d * INTERVAL '1 day' + INTERVAL '23 hours', '[)'))
                    ORDER BY d LIMIT 1""", {"u": user_id, "after": after_days}).fetchone()["t"]

        slot = free_evening(me, 1)
        # another football player of level 3-5 who is free at that time
        other = cur.execute(
            """SELECT ps.user_id FROM player_sports ps
                JOIN users u ON u.user_id = ps.user_id AND u.status = 'active'
               WHERE ps.sport_id = %(sport)s AND ps.skill_level BETWEEN 3 AND 5
                 AND ps.user_id <> %(me)s
                 AND NOT EXISTS (SELECT 1 FROM match_participants mp
                                   JOIN matches m ON m.match_id = mp.match_id
                                  WHERE mp.user_id = ps.user_id AND mp.status = 'confirmed'
                                    AND m.status = 'scheduled'
                                    AND tstzrange(m.starts_at, m.ends_at, '[)')
                                     && tstzrange(%(t)s::timestamptz - INTERVAL '1 hour',
                                                  %(t)s::timestamptz + INTERVAL '3 hours', '[)'))
               ORDER BY ps.user_id LIMIT 1""", {"sport": football, "me": me, "t": slot}).fetchone()["user_id"]
        print(f"demo player {me}, other player {other}; free evening: {slot:%d.%m.%Y %H:%M}")

        # ---------------- venues and courts (FR-10) ----------------
        venues = cur.execute(sql["R-V-1"], {"city": "İstanbul", "district": "Kadıköy", "status": None,
                                            "q": None, "sport_id": football, "indoor": None}).fetchall()
        show("R-V-1  football venues in Kadıköy (first 5)", venues[:5])
        venue_id = venues[0]["venue_id"]
        show("R-V-2  venue page", cur.execute(sql["R-V-2"], {"venue_id": venue_id}).fetchall())
        courts = cur.execute(sql["R-C-1"], {"venue_id": venue_id}).fetchall()
        show("R-C-1  its courts", courts)

        # an active football court of that venue that is free at the chosen time
        court_id = cur.execute(
            """SELECT c.court_id FROM courts c
                WHERE c.venue_id = %(v)s AND c.sport_id = %(s)s AND c.is_active
                  AND NOT EXISTS (SELECT 1 FROM matches m
                                   WHERE m.court_id = c.court_id AND m.status <> 'cancelled'
                                     AND tstzrange(m.starts_at, m.ends_at, '[)')
                                      && tstzrange(%(t)s::timestamptz, %(t)s::timestamptz + INTERVAL '3 hours', '[)'))
                ORDER BY c.court_id LIMIT 1""", {"v": venue_id, "s": football, "t": slot}).fetchone()["court_id"]

        # ---------------- matches (FR-11) ----------------
        match = {"user_id": me, "court_id": court_id, "title": "Kadıköy akşam maçı",
                 "description": "Demo maçı", "starts_at": slot, "duration_min": 90,
                 "capacity": 14, "min_skill": 3, "max_skill": 5, "court_cost": Decimal("3500")}
        m = cur.execute(sql["C-M-1"], match).fetchone()
        show("C-M-1  create a match: 3500 TL / 14 players -> the DB derives the fee", [m])
        mid = m["match_id"]
        print("  organizer row:", cur.execute(
            "SELECT user_id, status FROM match_participants WHERE match_id = %(m)s", {"m": mid}).fetchall(),
              "  confirmed_count:", cur.execute(
            "SELECT confirmed_count FROM matches WHERE match_id = %(m)s", {"m": mid}).fetchone()["confirmed_count"])

        rejected("C-M-1  another player books the same court 30 minutes later (BR-18)", "C-M-1",
                 {**match, "user_id": other, "starts_at": slot.replace(minute=30)})
        later = free_evening(me, (slot.date() - cur.execute("SELECT now()::date AS d").fetchone()["d"]).days + 1)
        rejected("C-M-1  capacity 40 (BR-08)", "C-M-1", {**match, "starts_at": later, "capacity": 40})
        rejected("C-M-1  a 7-hour match (BR-08)", "C-M-1", {**match, "starts_at": later, "duration_min": 420})
        rejected("C-M-1  court cost 60,000 TL (BR-19)", "C-M-1",
                 {**match, "starts_at": later, "court_cost": Decimal("60000")})
        show("C-M-1  skill range 1-2 does not include my level -> refused (FR-11)",
             cur.execute(sql["C-M-1"], {**match, "starts_at": later, "min_skill": 1, "max_skill": 2}).fetchall())
        court_b = cur.execute(
            """SELECT c.court_id FROM courts c
                WHERE c.sport_id = %(s)s AND c.is_active AND c.court_id <> %(c)s
                  AND NOT EXISTS (SELECT 1 FROM matches m
                                   WHERE m.court_id = c.court_id AND m.status <> 'cancelled'
                                     AND tstzrange(m.starts_at, m.ends_at, '[)')
                                      && tstzrange(%(t)s::timestamptz, %(t)s::timestamptz + INTERVAL '3 hours', '[)'))
                ORDER BY c.court_id LIMIT 1""", {"s": football, "c": court_id, "t": slot}).fetchone()["court_id"]
        show("C-M-1  a second match at the same time on another free court -> refused, "
             "the organizer would play twice (BR-11)",
             cur.execute(sql["C-M-1"], {**match, "court_id": court_b}).fetchall())

        show("R-C-1  the court now has one more upcoming match",
             [c for c in cur.execute(sql["R-C-1"], {"venue_id": venue_id}).fetchall() if c["court_id"] == court_id])

        # ---------------- complex query Q-06 (FR-10) ----------------
        complex_q = load_statements(HERE.parent / "complex_queries_m2.sql")
        show("Q-06  most popular football venues in İstanbul, last 90 days (top 5)",
             cur.execute(complex_q["Q-06"], {"city": "İstanbul", "district": None, "sport_id": football,
                                             "indoor": None, "venue_status": None}).fetchall()[:5])

        conn.rollback()
        print("\nrolled back - the database is unchanged")


if __name__ == "__main__":
    main()
