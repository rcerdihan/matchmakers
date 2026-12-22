"""Demo of the raw SQL CRUD for player_sports and match_participants.

Runs every statement of participation_crud.sql through psycopg with bound
parameters, connected as the least-privilege application role mm_app
(the same way the Flask app does). Everything happens in one transaction
that is ROLLED BACK at the end, so the demo can be repeated any number of
times without changing the seed data.

    python db/crud/participation_crud_demo.py
"""
import os
import re
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

DSN = os.environ.get("DATABASE_URL", "postgresql://mm_app:change-me@localhost:5432/matchmakers")
SQL_FILE = Path(__file__).with_name("participation_crud.sql")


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
    sql = load_statements(SQL_FILE)
    with psycopg.connect(DSN, row_factory=dict_row,
                         options="-c TimeZone=Europe/Istanbul") as conn:
        cur = conn.cursor()
        print("connected as", cur.execute("SELECT current_user AS u").fetchone()["u"])

        demo = cur.execute(
            "SELECT user_id FROM users WHERE email = 'demo@matchmakers.test'").fetchone()
        user_id = demo["user_id"]

        # ---------------- player_sports (FR-15) ----------------
        show("R-PS-1  my sports (before)", cur.execute(sql["R-PS-1"], {"user_id": user_id}).fetchall())

        new_sport = cur.execute(
            """SELECT s.sport_id, s.name,
                      (SELECT position_id FROM positions p WHERE p.sport_id = s.sport_id
                        ORDER BY position_id LIMIT 1) AS position_id
                 FROM sports s
                WHERE s.is_active
                  AND NOT EXISTS (SELECT 1 FROM player_sports ps
                                   WHERE ps.user_id = %(u)s AND ps.sport_id = s.sport_id)
                ORDER BY (SELECT count(*) FROM positions p WHERE p.sport_id = s.sport_id) DESC
                LIMIT 1""", {"u": user_id}).fetchone()
        p = {"user_id": user_id, "sport_id": new_sport["sport_id"], "skill_level": 2,
             "position_id": new_sport["position_id"], "looking_for_team": True}
        show(f"C-PS-1  add {new_sport['name']} (level 2)", cur.execute(sql["C-PS-1"], p).fetchall())

        p.update(skill_level=3, looking_for_team=False)
        show("U-PS-1  level 2 -> 3, not looking for a team", cur.execute(sql["U-PS-1"], p).fetchall())
        show("R-PS-1  my sports (after create + update)",
             cur.execute(sql["R-PS-1"], {"user_id": user_id}).fetchall())

        # constraint demo: level 7 is rejected by ps_skill_chk (BR-06)
        cur.execute("SAVEPOINT bad")
        try:
            cur.execute(sql["U-PS-1"], {**p, "skill_level": 7})
        except psycopg.errors.CheckViolation as e:
            print("\n=== U-PS-1  level 7 rejected by the DBMS:", e.diag.constraint_name)
        cur.execute("ROLLBACK TO SAVEPOINT bad")

        show("D-PS-1  remove the sport again", cur.execute(sql["D-PS-1"], p).fetchall())

        # ---------------- match_participants (FR-16, FR-28, FR-17) ----------------
        # an upcoming match the demo player can join: their sport, their level,
        # 3 free spots, no clash with their other matches
        match = cur.execute(
            """SELECT o.match_id, o.title, o.sport_name, o.free_spots
                 FROM v_open_matches o
                 JOIN player_sports ps ON ps.user_id = %(u)s AND ps.sport_id = o.sport_id
                WHERE o.free_spots >= 3
                  AND (o.min_skill IS NULL OR ps.skill_level BETWEEN o.min_skill AND o.max_skill)
                  AND NOT EXISTS (SELECT 1 FROM match_participants mp
                                   WHERE mp.match_id = o.match_id AND mp.user_id = %(u)s)
                  AND NOT EXISTS (SELECT 1 FROM match_participants x
                                    JOIN matches xm ON xm.match_id = x.match_id
                                   WHERE x.user_id = %(u)s AND x.status = 'confirmed'
                                     AND xm.status = 'scheduled'
                                     AND tstzrange(xm.starts_at, xm.ends_at, '[)')
                                      && tstzrange(o.starts_at, o.ends_at, '[)'))
                ORDER BY o.starts_at LIMIT 1""", {"u": user_id}).fetchone()
        m = {"match_id": match["match_id"], "user_id": user_id}
        print(f"\nmatch #{match['match_id']} '{match['title']}' ({match['sport_name']}), "
              f"free spots: {match['free_spots']}")

        def spots():
            r = cur.execute("SELECT capacity, confirmed_count FROM matches WHERE match_id = %(match_id)s",
                            m).fetchone()
            return f"confirmed_count={r['confirmed_count']} / capacity={r['capacity']}"

        print("  before join:", spots())
        show("C-MP-1a lock match row (FOR UPDATE)", cur.execute(sql["C-MP-1a"], m).fetchall())
        join = {**m, "guest_count": 1, "guest_note": "Arkadaşım Ali", "position_id": None,
                "guests_ok": True}
        show("C-MP-1b join with 1 guest", cur.execute(sql["C-MP-1b"], join).fetchall())
        print("  after join:", spots(), " (trigger added 1 + 1 guest)")

        show("C-MP-1b join again -> rejected (already confirmed)",
             cur.execute(sql["C-MP-1b"], join).fetchall())

        show("R-MP-1  participants of the match", cur.execute(sql["R-MP-1"], m).fetchall())

        cur.execute(sql["C-MP-1a"], m)
        show("U-MP-1  guests 1 -> 2",
             cur.execute(sql["U-MP-1"], {**m, "guest_count": 2, "guest_note": "Ali ve kızı (12)", "guests_ok": True}).fetchall())
        print("  after guest change:", spots())

        cur.execute(sql["C-MP-1a"], m)
        show("U-MP-2  leave the match (status -> left, guests leave too)",
             cur.execute(sql["U-MP-2"], m).fetchall())
        print("  after leave:", spots(), " (all 3 spots freed)")

        cur.execute(sql["C-MP-1a"], m)
        show("C-MP-1b re-join after leaving (row reactivated, BR-09)",
             cur.execute(sql["C-MP-1b"], {**join, "guest_count": 0, "guest_note": None}).fetchall())
        print("  after re-join:", spots())

        show("R-MP-2  my matches (latest 5)", cur.execute(sql["R-MP-2"], {"user_id": user_id}).fetchall()[:5])

        conn.rollback()
        print("\nrolled back - the database is unchanged")


if __name__ == "__main__":
    main()
