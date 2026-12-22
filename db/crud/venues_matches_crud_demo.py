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
    play = load_statements(HERE / "participation_crud.sql")   # Yusuf's join, used once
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
            """SELECT (SELECT user_id FROM users WHERE email = 'demo@matchmakers.test')  AS me,
                      (SELECT user_id FROM users WHERE email = 'admin@matchmakers.test') AS admin,
                      (SELECT sport_id FROM sports WHERE name = 'Football')             AS football"""
        ).fetchone()
        me, admin, football = ids["me"], ids["admin"], ids["football"]

        def free_evening(user_id, after_days):
            """First 20:00 local start, from `after_days` days on, with the player
            free from 19:00 to 23:00 (the demo moves the match by an hour)."""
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

        slot1 = free_evening(me, 1)                       # first match
        slot2 = free_evening(me, (slot1.date() - cur.execute(
            "SELECT (now())::date AS d").fetchone()["d"]).days + 1)   # second match, a later day
        # another football player of level 3-5 who is free at slot1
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
               ORDER BY ps.user_id LIMIT 1""", {"sport": football, "me": me, "t": slot1}).fetchone()["user_id"]
        print(f"demo player {me}, admin {admin}, other player {other}; free evenings: {slot1:%d.%m %H:%M}, {slot2:%d.%m %H:%M}")

        # ---------------- venues and courts (FR-10, FR-31) ----------------
        show("R-V-1  football venues in Kadıköy (first 5)",
             cur.execute(sql["R-V-1"], {"city": "İstanbul", "district": "Kadıköy", "status": None,
                                        "q": None, "sport_id": football, "indoor": None}).fetchall()[:5])

        new_venue = {"user_id": me, "name": "Moda Sahil Halı Saha", "city": "İstanbul",
                     "district": "Kadıköy", "address": "Moda Caddesi No:5",
                     "latitude": Decimal("40.982100"), "longitude": Decimal("29.025300"),
                     "sport_id": football, "court_name": "Saha 1", "is_indoor": False}
        show("R-V-3  similar venues before adding 'Moda Sahil Halı Saha' (FR-31)",
             cur.execute(sql["R-V-3"], new_venue).fetchall())
        v = cur.execute(sql["C-V-1"], new_venue).fetchone()
        show("C-V-1  add the venue together with its first court (unverified)", [v])
        rejected("C-V-1  the same name again in Kadıköy (BR-07)", "C-V-1", new_venue)
        rejected("C-V-1  latitude without longitude", "C-V-1",
                 {**new_venue, "name": "Moda Yeni Saha", "longitude": None})

        court2 = {"user_id": me, "venue_id": v["venue_id"], "sport_id": football,
                  "court_name": "Saha 2", "is_indoor": True}
        show("C-C-1  add a second (indoor) court", cur.execute(sql["C-C-1"], court2).fetchall())
        rejected("C-C-1  'saha 2' again - court names are unique per venue (BR-07)", "C-C-1",
                 {**court2, "court_name": "saha 2"})

        show("R-V-2  venue page", cur.execute(sql["R-V-2"], {"venue_id": v["venue_id"]}).fetchall())
        show("R-C-1  its courts", cur.execute(sql["R-C-1"], {"venue_id": v["venue_id"]}).fetchall())

        show("U-V-1  a player tries to verify the venue -> refused",
             cur.execute(sql["U-V-1"], {"venue_id": v["venue_id"], "user_id": me}).fetchall())
        show("U-V-1  the admin verifies it (BR-27)",
             cur.execute(sql["U-V-1"], {"venue_id": v["venue_id"], "user_id": admin}).fetchall())

        # ---------------- matches (FR-11, FR-13, FR-14, FR-29) ----------------
        match = {"user_id": me, "court_id": v["court_id"], "title": "Moda akşam maçı",
                 "description": "Demo maçı", "starts_at": slot1, "duration_min": 90,
                 "capacity": 14, "min_skill": 3, "max_skill": 5, "court_cost": Decimal("3500")}
        m = cur.execute(sql["C-M-1"], match).fetchone()
        show("C-M-1  create a match: 3500 TL / 14 players -> the DB derives the fee", [m])
        mid = m["match_id"]
        print("  organizer row:", cur.execute(
            "SELECT user_id, status FROM match_participants WHERE match_id = %(m)s", {"m": mid}).fetchall(),
              "  confirmed_count:", cur.execute(
            "SELECT confirmed_count FROM matches WHERE match_id = %(m)s", {"m": mid}).fetchone()["confirmed_count"])

        rejected("C-M-1  another player books the same court 30 minutes later (BR-18)", "C-M-1",
                 {**match, "user_id": other, "starts_at": slot1.replace(minute=30)})
        rejected("C-M-1  capacity 40 (BR-08)", "C-M-1",
                 {**match, "starts_at": slot2, "capacity": 40})
        rejected("C-M-1  a 7-hour match (BR-08)", "C-M-1",
                 {**match, "starts_at": slot2, "duration_min": 420})
        show("C-M-1  skill range 1-2 does not include my level 4 -> refused (FR-11)",
             cur.execute(sql["C-M-1"], {**match, "starts_at": slot2,
                                        "min_skill": 1, "max_skill": 2}).fetchall())

        edit = {**match, "match_id": mid, "capacity": 12, "duration_min": 60,
                "starts_at": slot1.replace(hour=21)}
        show("U-M-1  nobody joined yet: move to 21:00, 60 min, capacity 12 (fee recomputed)",
             cur.execute(sql["U-M-1"], edit).fetchall())

        cur.execute(play["C-MP-1a"], {"match_id": mid})
        show(f"(Yusuf's C-MP-1b) player {other} joins the match",
             cur.execute(play["C-MP-1b"], {"match_id": mid, "user_id": other, "guest_count": 0,
                                            "guest_note": None, "position_id": None,
                                            "guests_ok": False}).fetchall())
        show("U-M-1  somebody joined: capacity 12 -> 10 is refused (BR-17)",
             cur.execute(sql["U-M-1"], {**edit, "capacity": 10}).fetchall())
        show("U-M-1  ... but the title can change and the range can widen to 2-5",
             cur.execute(sql["U-M-1"], {**edit, "title": "Moda akşam maçı (2 kişi eksik)",
                                        "min_skill": 2}).fetchall())

        show("R-M-1  matches I organize (first 3)", cur.execute(sql["R-M-1"], {"user_id": me}).fetchall()[:3])

        # a second match: cancel it, then delete it (FR-13)
        m2 = cur.execute(sql["C-M-1"], {**match, "starts_at": slot2,
                                         "title": "İptal edilecek maç"}).fetchone()
        show("C-M-1  second match", [m2])
        show("U-M-2  cancel it -> a system message in the match room",
             cur.execute(sql["U-M-2"], {"match_id": m2["match_id"], "user_id": me}).fetchall())
        show("        the system message", cur.execute(
            "SELECT kind, sender_id, body FROM messages WHERE match_id = %(m)s", {"m": m2["match_id"]}).fetchall())
        show("D-M-1  delete the cancelled match (nobody else joined)",
             cur.execute(sql["D-M-1"], {"match_id": m2["match_id"], "user_id": me}).fetchall())
        show("D-M-1  delete the first match -> refused, a player has joined",
             cur.execute(sql["D-M-1"], {"match_id": mid, "user_id": me}).fetchall())

        show(f"U-M-4  transfer the organizer role to player {other} (FR-29)",
             cur.execute(sql["U-M-4"], {"match_id": mid, "user_id": me,
                                        "new_organizer_id": other}).fetchall())
        show("        the system message", cur.execute(
            "SELECT kind, body FROM messages WHERE match_id = %(m)s", {"m": mid}).fetchall())

        # result window (FR-14): a seed match that ended in the last 72 hours
        done = cur.execute(
            """SELECT match_id, organizer_id, title, ends_at FROM matches
                WHERE status = 'scheduled' AND ends_at < now() AND ends_at > now() - INTERVAL '72 hours'
                ORDER BY ends_at DESC LIMIT 1""").fetchone()
        if done:
            res = {"match_id": done["match_id"], "score_a": 5, "score_b": 3}
            show(f"U-M-3  match #{done['match_id']} ended {done['ends_at']:%d.%m %H:%M}: "
                 "a non-organizer tries to record the score -> refused",
                 cur.execute(sql["U-M-3"], {**res, "user_id": me if done["organizer_id"] != me else other}).fetchall())
            show("U-M-3  its organizer records 5-3 inside the 72-hour window",
                 cur.execute(sql["U-M-3"], {**res, "user_id": done["organizer_id"]}).fetchall())
        show("U-M-3  recording a result for a match that has not ended -> refused",
             cur.execute(sql["U-M-3"], {"match_id": mid, "user_id": other, "score_a": 1, "score_b": 0}).fetchall())

        # admin: deactivate and delete courts (FR-10)
        c2 = cur.execute("SELECT court_id FROM courts WHERE venue_id = %(v)s AND name = 'Saha 2'",
                         {"v": v["venue_id"]}).fetchone()["court_id"]
        show("U-C-1  admin deactivates 'Saha 2'",
             cur.execute(sql["U-C-1"], {"court_id": c2, "is_active": False, "user_id": admin}).fetchall())
        show("D-C-1  admin deletes 'Saha 2' (it never hosted a match)",
             cur.execute(sql["D-C-1"], {"court_id": c2, "user_id": admin}).fetchall())
        show("D-C-1  admin tries to delete 'Saha 1' -> refused, it has a match",
             cur.execute(sql["D-C-1"], {"court_id": v["court_id"], "user_id": admin}).fetchall())

        # ---------------- complex query Q-06 (FR-10) ----------------
        complex_q = load_statements(HERE.parent / "complex_queries_m2.sql")
        show("Q-06  most popular football venues in İstanbul, last 90 days (top 5)",
             cur.execute(complex_q["Q-06"], {"city": "İstanbul", "district": None, "sport_id": football,
                                             "indoor": None, "venue_status": None}).fetchall()[:5])

        conn.rollback()
        print("\nrolled back - the database is unchanged")


if __name__ == "__main__":
    main()
