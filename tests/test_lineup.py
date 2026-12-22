"""Organizer tools of FR-18: sides, removing a player, attendance."""
from conftest import FOOTBALL


def setup_match(world, levels=(5, 4, 3, 2), days=3):
    """A match whose organizer has level 5 and the other players the given levels."""
    organizer = world.user(level=levels[0])
    match = world.match(organizer, capacity=10, days=days)
    players = []
    for level in levels[1:]:
        uid = world.user(level=level, sport=FOOTBALL)
        world.conn.execute("INSERT INTO match_participants (match_id, user_id) VALUES (%s, %s)", (match, uid))
        players.append(uid)
    return match, organizer, players


def side_sums(world, match):
    rows = world.conn.execute(
        "SELECT mp.team_side, sum(ps.skill_level) AS total FROM match_participants mp "
        "JOIN player_sports ps ON ps.user_id = mp.user_id AND ps.sport_id = %s "
        "WHERE mp.match_id = %s GROUP BY mp.team_side", (FOOTBALL, match)).fetchall()
    return {r["team_side"]: r["total"] for r in rows}


def test_only_the_organizer_manages_players(world):
    match, organizer, players = setup_match(world)
    other = world.browser(players[0])
    assert "Only the organizer" in other.client.get(f"/matches/{match}/lineup", follow_redirects=True).text
    other.post(f"/matches/{match}/lineup/auto")
    assert side_sums(world, match) == {None: 14}                  # nothing changed
    assert world.browser(organizer).get(f"/matches/{match}/lineup").status_code == 200


def test_balanced_sides(world):
    match, organizer, _ = setup_match(world)                      # levels 5, 4, 3, 2
    world.browser(organizer).post(f"/matches/{match}/lineup/auto")
    assert side_sums(world, match) == {"A": 7, "B": 7}            # 5 + 2 and 4 + 3


def test_balanced_sides_count_the_guests(world):
    """Two guests of one player are three people of the same level on one side."""
    match, organizer, players = setup_match(world, levels=(5, 4, 4, 3, 3, 3))
    world.conn.execute("UPDATE match_participants SET guest_count = 2 WHERE match_id = %s AND user_id = %s",
                       (match, players[0]))
    boss = world.browser(organizer)
    assert "side A: 4 players, level sum 15" in boss.get(f"/matches/{match}/lineup").text
    boss.post(f"/matches/{match}/lineup/auto")
    people = world.conn.execute("SELECT team_side, sum(1 + guest_count) AS n FROM match_participants "
                                "WHERE match_id = %s GROUP BY team_side", (match,)).fetchall()
    assert {r["team_side"]: r["n"] for r in people} == {"A": 4, "B": 4}


def test_side_is_checked_by_the_database(world):
    match, organizer, players = setup_match(world)
    page = world.browser(organizer).post(f"/matches/{match}/lineup/{players[0]}/side", team_side="C")
    assert "A side is A or B." in page.text
    assert world.one("SELECT team_side FROM match_participants WHERE match_id = %s AND user_id = %s",
                     match, players[0])["team_side"] is None


def test_removed_player_frees_spots_and_cannot_rejoin(world):
    match, organizer, players = setup_match(world)
    world.conn.execute("UPDATE match_participants SET guest_count = 1 WHERE match_id = %s AND user_id = %s",
                       (match, players[0]))
    taken = "SELECT confirmed_count AS n FROM matches WHERE match_id = %s"
    assert world.one(taken, match)["n"] == 5
    boss = world.browser(organizer)
    assert "Player removed" in boss.post(f"/matches/{match}/lineup/{players[0]}/remove").text
    assert world.one(taken, match)["n"] == 3                      # the player and the guest
    assert "You joined" not in world.browser(players[0]).post(f"/matches/{match}/join").text
    assert "Not removed" in boss.post(f"/matches/{match}/lineup/{organizer}/remove").text


def test_attendance_only_after_the_start(world):
    match, organizer, players = setup_match(world)
    page = world.browser(organizer).post(f"/matches/{match}/attendance", present=[str(players[0])])
    assert "Not saved" in page.text

    match, organizer, players = setup_match(world, days=-0.02)     # started half an hour ago
    page = world.browser(organizer).post(f"/matches/{match}/attendance",
                                         present=[str(organizer), str(players[0])])
    assert "Attendance saved: 2 of 4 players came" in page.text
    came = world.conn.execute("SELECT user_id, attended FROM match_participants WHERE match_id = %s",
                              (match,)).fetchall()
    assert {r["user_id"]: r["attended"] for r in came} == {
        organizer: True, players[0]: True, players[1]: False, players[2]: False}


def test_guests_need_the_responsibility_box(world):
    """BR-25, FR-28: guests only when the host takes responsibility for minors."""
    match, user = world.match(world.user(), capacity=6), world.user()
    player = world.browser(user)
    taken = "SELECT confirmed_count AS n FROM matches WHERE match_id = %s"
    assert "tick the box" in player.post(f"/matches/{match}/join", guest_count="1").text
    assert world.one(taken, match)["n"] == 1
    assert "with 1 guest" in player.post(f"/matches/{match}/join", guest_count="1",
                                         guest_responsibility="yes").text
    assert "tick the box" in player.post(f"/matches/{match}/guests", guest_count="2").text
    player.post(f"/matches/{match}/guests", guest_count="0")              # no guests, no box
    assert world.one(taken, match)["n"] == 2
