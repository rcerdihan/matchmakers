"""Private messages, moderation, system messages, the admin dashboard and the
time-based rules (Eren Yahya Yöndeş): FR-09, FR-26, FR-27, NFR-10, NFR-12."""
import pytest
from psycopg import errors

from app import db
from app.teams import leave_all_teams


def team_with_member(world):
    """A team with its captain and one more active member."""
    captain, member = world.user(), world.user()
    world.browser(captain).post("/teams/new", name=f"Team {captain}", sport_id="1",
                                city="İstanbul", max_members="10")
    team = world.one("SELECT team_id FROM teams WHERE captain_id = %s", captain)["team_id"]
    world.conn.execute("INSERT INTO team_members (team_id, user_id, status, joined_at) "
                       "VALUES (%s, %s, 'active', now())", (team, member))
    return team, captain, member


def test_private_inquiry_and_reply(world):
    organizer, asker, other = world.user(), world.user(), world.user()
    match = world.match(organizer)
    text = "Do you need a goalkeeper?"
    world.browser(asker).post("/messages/private", match_id=match, recipient_id=organizer, body=text)
    assert text in world.browser(organizer).get("/me/messages").text
    world.browser(organizer).post("/messages/private", match_id=match, recipient_id=asker, body="Yes, come!")
    assert "Yes, come!" in world.browser(asker).get("/me/messages").text
    assert text not in world.browser(other).get("/me/messages").text
    # one side must be the organizer (BR-24)
    world.browser(asker).post("/messages/private", match_id=match, recipient_id=other, body="Hi")
    assert world.one("SELECT COUNT(*) AS n FROM messages WHERE match_id = %s", match)["n"] == 2


def test_line_breaks_and_blank_messages(world):
    """A line break counts as one character; blank text is not a message."""
    captain = world.user()
    boss = world.browser(captain)
    boss.post("/teams/new", name="Long Talk", sport_id="1", city="İstanbul", max_members="5")
    team = world.one("SELECT team_id FROM teams WHERE captain_id = %s", captain)["team_id"]
    stored = "SELECT body FROM messages WHERE team_id = %s AND kind = 'user'"
    for blank in ("", "  ", " \r\n\t"):
        assert "Write a message first." in boss.post(f"/teams/{team}/room", body=blank).text
    assert world.one(stored, team) is None
    assert "Message posted." in boss.post(f"/teams/{team}/room", body="a\r\n" * 499 + "ok").text
    assert world.one(stored, team)["body"] == "a\n" * 499 + "ok"
    assert "at most 1000 characters" in boss.post(f"/teams/{team}/room", body="a" * 1001).text


def test_only_an_admin_hides_and_shows_messages(world):
    player, admin = world.user(), world.user(role="admin")
    match = world.match(player)
    room = f"/matches/{match}/room"
    browser, moderator = world.browser(player), world.browser(admin)
    browser.post(room, body="Rude words")
    message = world.one("SELECT message_id FROM messages WHERE match_id = %s", match)["message_id"]
    browser.post(f"/messages/{message}/hide")
    assert "Rude words" in browser.get(room).text
    moderator.post(f"/messages/{message}/hide")
    assert "Rude words" not in browser.get(room).text
    assert "Rude words" in moderator.get(room).text
    moderator.post(f"/messages/{message}/show")
    assert "Rude words" in browser.get(room).text


def test_a_player_who_left_cannot_read_the_room(world):
    organizer, player = world.user(), world.user()
    match = world.match(organizer)
    browser = world.browser(player)
    browser.post(f"/matches/{match}/join", guest_count="0")
    world.browser(organizer).post(f"/matches/{match}/room", body="Meet at the gate")
    assert "Meet at the gate" in browser.get(f"/matches/{match}/room").text
    browser.post(f"/matches/{match}/leave")
    assert "Meet at the gate" not in browser.get(f"/matches/{match}/room").text


def test_new_captain_is_announced_in_the_team_room(world):
    team, captain, member = team_with_member(world)
    stranger = world.user()
    browser = world.browser(captain)
    browser.post(f"/teams/{team}/transfer", new_captain=stranger)      # not a member: refused
    browser.post(f"/teams/{team}/transfer", new_captain=captain)       # nothing changes
    assert world.one("SELECT COUNT(*) AS n FROM messages WHERE team_id = %s", team)["n"] == 0
    browser.post(f"/teams/{team}/transfer", new_captain=member)
    assert world.one("SELECT captain_id FROM teams WHERE team_id = %s", team)["captain_id"] == member
    note = world.one("SELECT kind, sender_id, body FROM messages WHERE team_id = %s", team)
    name = world.one("SELECT last_name FROM player_profiles WHERE user_id = %s", member)["last_name"]
    assert note["kind"] == "system" and note["sender_id"] is None and name in note["body"]
    assert note["body"] in browser.get(f"/teams/{team}/room").text


def test_captain_who_leaves_all_teams_is_announced(world):
    team, captain, member = team_with_member(world)
    db.run_transaction(lambda conn: leave_all_teams(conn, captain))
    assert world.one("SELECT captain_id FROM teams WHERE team_id = %s", team)["captain_id"] == member
    notes = world.conn.execute("SELECT kind FROM messages WHERE team_id = %s", (team,)).fetchall()
    assert [n["kind"] for n in notes] == ["system"]


@pytest.mark.parametrize("columns, values", [
    ("sender_id, kind, body", "%(user)s, 'system', 'fake'"),                  # msg_system_chk
    ("sender_id, body", "%(user)s, ''"),                                      # msg_body_chk
    ("sender_id, recipient_id, body", "%(user)s, %(user)s, 'note to self'"),  # msg_self_chk
])
def test_message_rules_of_the_database(world, columns, values):
    user = world.user()
    with pytest.raises(errors.CheckViolation):
        db.execute(f"INSERT INTO messages (match_id, {columns}) VALUES (%(match)s, {values}) "
                   "RETURNING message_id", {"match": world.match(user), "user": user})


def test_dashboard_numbers(app, world):
    """A new sport, so that rows of other tests do not change the numbers."""
    from app.catalog import C
    admin = world.browser(world.user(role="admin"))
    admin.post("/sports", name="Padel", default_team_size="2")
    sport = world.one("SELECT sport_id FROM sports WHERE name = 'Padel'")["sport_id"]
    organizer = world.user(level=2, sport=sport)
    world.user(level=5, sport=sport)
    suspended = world.user(level=5, sport=sport)
    world.conn.execute("UPDATE users SET status = 'suspended' WHERE user_id = %s", (suspended,))
    court = world.court(sport)
    world.match(organizer, capacity=4, court=court)                    # 1 of 4 spots: 25 %
    world.match(organizer, capacity=2, court=court, days=5)            # 1 of 2 spots: 50 %
    old = world.match(organizer, capacity=4, court=court, days=-10)
    world.conn.execute("UPDATE matches SET status = 'unreported' WHERE match_id = %s", (old,))

    players = {r["sport"]: r for r in db.query(C()["R-DB-1"])}
    matches = {r["sport"]: r for r in db.query(C()["R-DB-2"])}
    assert players["Padel"]["players"] == 2
    assert [players["Padel"][f"level_{n}"] for n in range(1, 6)] == [0, 1, 0, 0, 1]
    assert (matches["Padel"]["upcoming"], matches["Padel"]["unreported"]) == (2, 1)
    assert float(matches["Padel"]["avg_fill_pct"]) == 37.5
    assert matches[None]["upcoming"] == sum(r["upcoming"] for s, r in matches.items() if s)
    page = admin.get("/sports/demand").text
    assert "Padel" in page and "37.5%" in page and "All sports" in page


def test_maintenance_job_applies_the_time_rules(app, world):
    organizer = world.user()
    late, recent = world.match(organizer, days=-5), world.match(organizer, days=-2)
    for digit, age in (("a", "31 minutes"), ("b", "5 minutes")):
        world.conn.execute(
            "INSERT INTO password_reset_tokens (user_id, token_hash, created_at, expires_at) "
            "VALUES (%s, %s, now() - %s::interval, now() - %s::interval + INTERVAL '30 minutes')",
            (organizer, digit * 64, age, age))
    run = app.test_cli_runner()
    assert run.invoke(args=["venues", "maintenance"]).exit_code == 0

    def status(match):
        return world.one("SELECT status FROM matches WHERE match_id = %s", match)["status"]
    assert (status(late), status(recent)) == ("unreported", "scheduled")      # 72-hour window
    left = world.conn.execute("SELECT token_hash FROM password_reset_tokens WHERE user_id = %s",
                              (organizer,)).fetchall()
    assert [t["token_hash"][0] for t in left] == ["b"]                        # 30 minutes
    assert "0 match(es)" in run.invoke(args=["venues", "maintenance"]).output  # idempotent
