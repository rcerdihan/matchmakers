"""Account self-service, administration and reset security (M4)."""
from datetime import timedelta

from werkzeug.security import generate_password_hash, check_password_hash

from app import accounts
from app.rate_limits import limiter


def test_delete_account_hands_over_and_leaves(world):
    uid, other = world.user(), world.user()
    first = world.match(uid)
    second = world.match(uid)
    third = world.match(other)
    world.conn.execute("INSERT INTO match_participants (match_id,user_id,guest_count) VALUES (%s,%s,1),(%s,%s,2)",
                       (first, other, third, uid))
    with world.conn.transaction():
        team = world.one("INSERT INTO teams (name,sport_id,captain_id,city) "
                         "VALUES ('Account deletion team',1,%s,'Istanbul') RETURNING team_id", uid)["team_id"]
        world.conn.execute("INSERT INTO team_members (team_id,user_id,status,joined_at) "
                           "VALUES (%s,%s,'active',now()),(%s,%s,'active',now())", (team, uid, team, other))
    player = world.browser(uid)
    assert "account has been deleted" in player.post("/me/profile/delete", confirm="yes").text
    assert world.one("SELECT organizer_id FROM matches WHERE match_id=%s", first)["organizer_id"] == other
    assert world.one("SELECT status FROM matches WHERE match_id=%s", second)["status"] == "cancelled"
    rows = world.conn.execute("SELECT status,guest_count FROM match_participants WHERE user_id=%s", (uid,)).fetchall()
    assert all(r["status"] == "left" and r["guest_count"] == 0 for r in rows)
    assert world.one("SELECT status FROM users WHERE user_id=%s", uid)["status"] == "deleted"
    assert world.one("SELECT 1 FROM player_profiles WHERE user_id=%s", uid) is None
    assert world.one("SELECT captain_id FROM teams WHERE team_id=%s", team)["captain_id"] == other
    assert world.one("SELECT status FROM team_members WHERE team_id=%s AND user_id=%s", team, uid)["status"] == "left"
    assert player.get("/me/profile").status_code == 302


def test_delete_rolls_back_if_team_cleanup_fails(world, monkeypatch):
    uid, other = world.user(), world.user()
    match = world.match(uid)
    world.conn.execute("INSERT INTO match_participants (match_id,user_id) VALUES (%s,%s)", (match, other))

    def fail(conn, user_id):
        raise RuntimeError("simulated team cleanup failure")

    monkeypatch.setattr(accounts, "leave_all_teams", fail)
    player = world.browser(uid)
    assert player.post("/me/profile/delete", confirm="yes").status_code == 500
    assert world.one("SELECT organizer_id FROM matches WHERE match_id=%s", match)["organizer_id"] == uid
    assert world.one("SELECT status FROM match_participants WHERE match_id=%s AND user_id=%s", match, uid)["status"] == "confirmed"
    assert world.one("SELECT status FROM users WHERE user_id=%s", uid)["status"] == "active"
    assert player.get("/me/profile").status_code == 200


def test_admin_manage_and_search(world):
    admin, target = world.user(role="admin"), world.user()
    admin_browser, player = world.browser(admin), world.browser(target)
    assert world.browser().get("/admin/users").status_code == 403
    assert player.get("/admin/users").status_code == 403
    email = world.one("SELECT email FROM users WHERE user_id=%s", target)["email"]
    assert email in admin_browser.get("/admin/users?q=" + email).text
    assert "Weekly activity" in admin_browser.get("/admin/users").text
    assert player.post(f"/admin/users/{target}", role="admin").status_code == 403
    admin_browser.post(f"/admin/users/{target}", status="suspended")
    assert world.one("SELECT status FROM users WHERE user_id=%s", target)["status"] == "suspended"
    assert player.get("/me/profile").status_code == 302
    admin_browser.post(f"/admin/users/{target}", status="active")
    admin_browser.post(f"/admin/users/{target}", role="admin")
    row = world.one("SELECT role,status,session_version FROM users WHERE user_id=%s", target)
    assert row == {"role": "admin", "status": "active", "session_version": 4}


def test_public_profile_and_change_password(world):
    uid, viewer = world.user(level=4), world.user()
    email = world.one("SELECT email FROM users WHERE user_id=%s", uid)["email"]
    page = world.browser(viewer).get(f"/players/{uid}").text
    assert email not in page and "Football" in page and "Frequent teammates" in page
    world.conn.execute("UPDATE users SET password_hash=%s WHERE user_id=%s",
                       (generate_password_hash("old-password"), uid))
    player = world.browser(uid)
    assert "incorrect" in player.post("/me/profile/password", old_password="wrong", password="new-password",
                                      password_confirm="new-password").text
    assert "Password changed" in player.post("/me/profile/password", old_password="old-password",
                                              password="new-password", password_confirm="new-password").text
    row = world.one("SELECT password_hash,session_version FROM users WHERE user_id=%s", uid)
    assert check_password_hash(row["password_hash"], "new-password")
    assert row["session_version"] == 2
    assert player.get("/me/profile").status_code == 200


def test_reset_single_use_and_expired_tokens(world, monkeypatch):
    limiter.reset()
    uid = world.user()
    email = world.one("SELECT email FROM users WHERE user_id=%s", uid)["email"]
    sent = []
    monkeypatch.setattr(accounts, "send_reset_email", lambda email, token: sent.append(token))
    guest = world.browser()
    for address in (email, email, "absent@example.test"):
        assert accounts.RESET_MESSAGE in guest.post("/forgot", email=address).text
    assert len(sent) == 2
    rows = world.conn.execute("SELECT token_hash,created_at,expires_at FROM password_reset_tokens WHERE user_id=%s", (uid,)).fetchall()
    assert {r["token_hash"] for r in rows} == {accounts.token_digest(t) for t in sent}
    assert all(r["expires_at"] - r["created_at"] == timedelta(minutes=30) for r in rows)
    world.conn.execute("UPDATE users SET failed_login_count=5,locked_until=now()+interval '15 minutes' WHERE user_id=%s", (uid,))
    old_session = world.browser(uid)
    assert "Password changed" in guest.post("/reset/" + sent[0], password="new-password",
                                           password_confirm="new-password").text
    row = world.one("SELECT password_hash,failed_login_count,locked_until,session_version FROM users WHERE user_id=%s", uid)
    assert check_password_hash(row["password_hash"], "new-password")
    assert (row["failed_login_count"], row["locked_until"], row["session_version"]) == (0, None, 2)
    assert old_session.get("/me/profile").status_code == 302
    for token in sent:
        assert guest.get("/reset/" + token).status_code == 400
    world.conn.execute("INSERT INTO password_reset_tokens (user_id,token_hash,created_at,expires_at) "
                       "VALUES (%s,%s,now()-interval '31 minutes',now()-interval '1 minute')", (uid, accounts.token_digest("expired")))
    assert guest.get("/reset/expired").status_code == 400
    limiter.reset()


def test_ip_limits(world):
    limiter.reset()
    guest = world.browser()
    for _ in range(5):
        assert guest.post("/forgot", email="absent@example.test").status_code == 200
    assert guest.post("/forgot", email="absent@example.test").status_code == 429
    for _ in range(20):
        assert guest.post("/login", email="absent@example.test", password="wrong").status_code == 200
    assert guest.post("/login", email="absent@example.test", password="wrong").status_code == 429
    limiter.reset()
