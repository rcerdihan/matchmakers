"""Create, read, update and delete through the pages of every area."""
import re
from datetime import datetime, timedelta
from html import unescape

from conftest import FOOTBALL, TENNIS


def test_accounts_register_login_edit_logout(world):
    guest = world.browser()
    form = {"first_name": "Ayşe", "last_name": "Deneme", "city": "İstanbul", "email": "ayse@example.test",
            "password": "long-password", "password_confirm": "long-password", "birth_date": "2000-05-05"}
    for confirm in ("other-password", ""):
        assert "do not match" in guest.post("/register", **{**form, "password_confirm": confirm}).text
    assert world.one("SELECT 1 FROM users WHERE email = %s", form["email"]) is None
    assert "Account created" in guest.post("/register", **form).text
    assert "already registered" in guest.post("/register", **{**form, "email": "AYSE@example.test"}).text
    assert "Could not log in" in guest.post("/login", email=form["email"], password="wrong").text
    assert "Ayşe" in guest.post("/login", email=form["email"], password=form["password"]).text
    with guest.client.session_transaction() as session:
        token = session["account_csrf"]
    guest.post("/me/profile", csrf_token=token, first_name="Fatma", last_name="Deneme", city="Ankara")
    assert world.one("SELECT p.city FROM player_profiles p JOIN users u USING (user_id) WHERE u.email = %s",
                     form["email"])["city"] == "Ankara"
    guest.post("/logout", csrf_token=token)
    assert guest.get("/me/profile").status_code == 302


def test_account_is_locked_after_five_wrong_passwords(world):
    guest = world.browser()
    guest.post("/register", first_name="Can", last_name="Kilit", city="İstanbul", email="can@example.test",
               password="long-password", password_confirm="long-password", birth_date="2000-05-05")
    for _ in range(5):
        guest.post("/login", email="can@example.test", password="wrong")
    assert "Could not log in" in guest.post("/login", email="can@example.test", password="long-password").text


def test_sports_catalog(world):
    admin, player = world.browser(world.user(role="admin")), world.browser(world.user())
    player.post("/sports", name="Curling", default_team_size="4")
    assert world.one("SELECT 1 FROM sports WHERE name = 'Curling'") is None
    admin.post("/sports", name="Curling", default_team_size="4")
    sport = world.one("SELECT sport_id FROM sports WHERE name = 'Curling'")["sport_id"]
    admin.post(f"/sports/{sport}/positions", code="SK", name="Skip")
    assert "Skip" in player.get(f"/sports/{sport}").text
    admin.post(f"/sports/{sport}/edit", name="Curling", default_team_size="3", is_active="on")
    assert world.one("SELECT default_team_size AS n FROM sports WHERE sport_id = %s", sport)["n"] == 3
    admin.post(f"/sports/{sport}/delete")
    assert world.one("SELECT 1 FROM sports WHERE sport_id = %s", sport) is None


def test_blank_and_awkward_catalog_names(world):
    admin = world.browser(world.user(role="admin"))
    assert "Enter a name." in admin.post("/sports", name="  ", default_team_size="4").text
    assert "Players per side must be" in admin.post("/sports", name="Polo", default_team_size="40").text
    assert "already exists" in admin.post("/sports", name="FOOTBALL", default_team_size="7").text
    admin.post("/sports", name="Rock'n Ball", default_team_size="4")
    sport = world.one("SELECT sport_id FROM sports WHERE name = %s", "Rock'n Ball")["sport_id"]
    assert "Enter a code and a name." in admin.post(f"/sports/{sport}/positions", code=" ", name="Goalie").text
    admin.post(f"/sports/{sport}/positions", code="GO", name="Goalie's")
    page = admin.get(f"/sports/{sport}").text
    assert "Delete Goalie\\u0027s?" in page and "Delete Goalie's" not in page   # the question stays valid JavaScript
    position = world.one("SELECT position_id FROM positions WHERE sport_id = %s", sport)["position_id"]
    assert admin.post(f"/positions/{position}/delete").status_code == 200      # no sport_id: back to the list
    admin.post(f"/sports/{sport}/delete")


def test_position_of_another_sport_is_refused(world):
    user = world.user(level=None)
    page = world.browser(user).post("/me/sports/add", sport_id=str(TENNIS), skill_level="3", position_id="1")
    assert "belongs to another sport" in page.text and "ps_position_fk" not in page.text
    assert world.one("SELECT 1 FROM player_sports WHERE user_id = %s", user) is None


def test_bio_with_line_breaks(world):
    user = world.user()
    form = {"first_name": "Ada", "last_name": "Kaya", "city": "İstanbul", "bio": "line\r\n" * 99 + "12345"}
    assert "Profile updated." in world.browser(user).post("/me/profile", **form).text       # 500 characters


def test_my_sports(world):
    user = world.user(level=None)
    player = world.browser(user)
    level = "SELECT skill_level FROM player_sports WHERE user_id = %s"
    player.post("/me/sports/add", sport_id="1", skill_level="2")
    assert world.one(level, user)["skill_level"] == 2
    player.post("/me/sports/1/update", skill_level="4")
    assert world.one(level, user)["skill_level"] == 4
    player.post("/me/sports/1/delete")
    assert world.one(level, user) is None


def test_match_create_edit_cancel(world):
    user, other = world.user(), world.user()
    organizer, court = world.browser(user), world.court()
    start = (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%dT19:00")
    form = {"court_id": court, "title": "Friday football", "starts_at": start, "duration_min": "60",
            "capacity": "14", "court_cost": "1400"}
    assert "Fee per player: 100 TL" in organizer.post("/matches/new", **form).text
    match = world.one("SELECT match_id FROM matches WHERE organizer_id = %s", user)["match_id"]
    assert "already booked" in world.browser(other).post("/matches/new", **form).text
    world.browser(other).post(f"/matches/{match}/edit", **{**form, "title": "Stolen"})
    organizer.post(f"/matches/{match}/edit", **{**form, "title": "Friday match"})
    assert world.one("SELECT title FROM matches WHERE match_id = %s", match)["title"] == "Friday match"
    organizer.post(f"/matches/{match}/cancel")
    assert world.one("SELECT status FROM matches WHERE match_id = %s", match)["status"] == "cancelled"


def test_join_guests_leave(world):
    match, user = world.match(world.user(), capacity=4), world.user()
    player = world.browser(user)
    taken = "SELECT confirmed_count AS n FROM matches WHERE match_id = %s"
    assert "You joined the match" in player.post(f"/matches/{match}/join", guest_count="0").text
    assert "already joined" in player.post(f"/matches/{match}/join", guest_count="0").text
    player.post(f"/matches/{match}/guests", guest_count="2", guest_responsibility="yes")
    assert world.one(taken, match)["n"] == 4
    assert "Not enough free spots" in world.browser(world.user()).post(f"/matches/{match}/join").text
    player.post(f"/matches/{match}/leave")
    assert world.one(taken, match)["n"] == 1


def test_join_checks_level_and_sport(world):
    match = world.match(world.user(level=4), levels=(4, 5))
    assert "outside the match range" in world.browser(world.user(level=1)).post(f"/matches/{match}/join").text
    assert "not in your profile" in world.browser(world.user(level=None)).post(f"/matches/{match}/join").text


def test_venue_with_court(world):
    world.court()                                                 # makes Kadıköy a known district
    page = world.browser(world.user()).post("/venues/new", name="Yeni Saha", place="İstanbul|Kadıköy",
                                            court_name="Saha 1", sport_id=str(FOOTBALL), confirm="1")
    assert "Yeni Saha" in page.text
    assert world.one("SELECT status FROM venues WHERE name = 'Yeni Saha'")["status"] == "unverified"


def test_team_life_cycle(world):
    captain, member = world.user(), world.user()
    boss, player, admin = world.browser(captain), world.browser(member), world.browser(world.user(role="admin"))
    form = {"name": "Test FC", "sport_id": "1", "city": "İstanbul", "max_members": "10", "is_recruiting": "on"}
    assert "Enter a number from 2 to 40" in boss.post("/teams/new", **{**form, "max_members": "99"}).text
    boss.post("/teams/new", **form)
    team = world.one("SELECT team_id FROM teams WHERE captain_id = %s", captain)["team_id"]
    status = "SELECT status FROM team_members WHERE team_id = %s AND user_id = %s"
    assert "Test FC" in player.get("/teams/for-me").text
    player.post(f"/teams/{team}/join")
    player.post(f"/teams/{team}/approve/{member}")                # only the captain may approve
    assert world.one(status, team, member)["status"] == "pending"
    boss.post(f"/teams/{team}/approve/{member}")
    assert world.one(status, team, member)["status"] == "active"
    player.post(f"/teams/{team}/edit", **{**form, "name": "Stolen"})
    boss.post(f"/teams/{team}/edit", **{**form, "name": "Test United"})
    assert world.one("SELECT name FROM teams WHERE team_id = %s", team)["name"] == "Test United"
    player.post(f"/teams/{team}/delete")
    assert world.one("SELECT 1 FROM teams WHERE team_id = %s", team)
    admin.post(f"/teams/{team}/delete")
    assert world.one("SELECT 1 FROM teams WHERE team_id = %s", team) is None


def test_full_team_does_not_recruit(world):
    captain, member, late = world.user(), world.user(), world.user()
    boss, player = world.browser(captain), world.browser(late)
    boss.post("/teams/new", name="Two  Of   Us", sport_id="1", city="Ankara", max_members="2", is_recruiting="on")
    team = world.one("SELECT team_id, name FROM teams WHERE captain_id = %s", captain)
    assert team["name"] == "Two Of Us"
    team, search = team["team_id"], "/teams?sport_id=1&city=Ankara"
    assert "Request to join" in player.get(f"/teams/{team}").text
    world.browser(member).post(f"/teams/{team}/join")
    boss.post(f"/teams/{team}/approve/{member}")
    page = player.get(f"/teams/{team}").text
    assert "This team is full." in page and "Request to join" not in page
    assert "This team is full." in player.post(f"/teams/{team}/join").text
    assert world.one("SELECT 1 FROM team_members WHERE user_id = %s", late) is None
    assert "Two Of Us" in player.get(search).text
    assert "Two Of Us" not in player.get(search + "&recruiting=on").text


def test_former_members_are_listed(world):
    captain, leaver, kicked = world.user(), world.user(), world.user()
    boss = world.browser(captain)
    boss.post("/teams/new", name="History FC", sport_id="1", city="İstanbul", max_members="10",
              is_recruiting="on")
    team = world.one("SELECT team_id FROM teams WHERE captain_id = %s", captain)["team_id"]
    assert "Former members" not in boss.get(f"/teams/{team}").text
    for user in (leaver, kicked):
        world.browser(user).post(f"/teams/{team}/join")
        boss.post(f"/teams/{team}/approve/{user}")
    world.browser(leaver).post(f"/teams/{team}/leave")
    boss.post(f"/teams/{team}/remove/{kicked}")
    former = boss.get(f"/teams/{team}").text.split("Former members")[1].split("</table>")[0]
    for user in (leaver, kicked):
        name = world.one("SELECT last_name FROM player_profiles WHERE user_id = %s", user)["last_name"]
        assert name in former


def test_team_search_pages(world):
    """45 teams of different sizes: every team is on exactly one of the three pages."""
    for i in range(45):
        members = [world.user(sport=TENNIS) for _ in range(1 + i % 3)]
        with world.conn.transaction():
            team = world.one("INSERT INTO teams (name, sport_id, captain_id, city) VALUES (%s, %s, %s, 'Bursa') "
                             "RETURNING team_id", f"Çift & Tek {i}", TENNIS, members[0])["team_id"]
            for user in members:
                world.conn.execute("INSERT INTO team_members (team_id, user_id, status, joined_at) "
                                   "VALUES (%s, %s, 'active', now())", (team, user))
    player, url, pages = world.browser(world.user()), f"/teams?sport_id={TENNIS}&city=Bursa", []
    while url:
        page = player.get(url).text
        pages.append(re.findall(r'href="/teams/(\d+)"', page))
        link = re.search(r'href="([^"]*)">Next 20', page)
        url = unescape(link[1]) if link else None
    assert [len(p) for p in pages] == [20, 20, 5]
    assert len({team for page in pages for team in page}) == 45


def test_old_team_requests_expire(app, world):
    captain, member = world.user(), world.user()
    world.browser(captain).post("/teams/new", name="Slow FC", sport_id="1", city="İstanbul", max_members="10")
    team = world.one("SELECT team_id FROM teams WHERE captain_id = %s", captain)["team_id"]
    world.conn.execute("INSERT INTO team_members (team_id, user_id, requested_at) "
                       "VALUES (%s, %s, now() - INTERVAL '15 days')", (team, member))
    assert "1 join request" in app.test_cli_runner().invoke(args=["teams", "expire-requests"]).output
    assert world.one("SELECT status FROM team_members WHERE user_id = %s", member)["status"] == "expired"


def test_match_room(world):
    user = world.user()
    match, player, stranger = world.match(user), world.browser(user), world.browser(world.user())
    assert "See you there" in player.post(f"/matches/{match}/room", body="See you there").text
    stranger.post(f"/matches/{match}/room", body="Let me in")
    messages = world.conn.execute("SELECT message_id, body FROM messages WHERE match_id = %s", (match,)).fetchall()
    assert [m["body"] for m in messages] == ["See you there"]
    player.post(f"/messages/{messages[0]['message_id']}/delete")
    assert "See you there" not in player.get(f"/matches/{match}/room").text
