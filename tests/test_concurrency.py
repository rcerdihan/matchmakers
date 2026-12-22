"""Requests that arrive at the same moment (NFR-06, NFR-07)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest
from psycopg import errors

from app import db


def at_once(jobs):
    """Run all jobs in parallel; the barrier releases them together."""
    barrier = Barrier(len(jobs))

    def run(job):
        barrier.wait()
        return job()
    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))


def test_50_joins_for_one_spot(world):
    match = world.match(world.user(), capacity=2)                 # the organizer has the other spot
    players = [world.browser(world.user()) for _ in range(50)]
    pages = at_once([lambda p=p: p.post(f"/matches/{match}/join", guest_count="0").text for p in players])
    assert sum("You joined the match" in page for page in pages) == 1
    assert sum("Not enough free spots" in page for page in pages) == 49
    assert world.one("SELECT confirmed_count FROM matches WHERE match_id = %s", match)["confirmed_count"] == 2
    assert world.one("SELECT count(*) AS n FROM match_participants WHERE match_id = %s "
                     "AND status = 'confirmed'", match)["n"] == 2


def test_20_bookings_of_the_same_court_slot(world):
    court = world.court()
    start = (datetime.now() + timedelta(days=9)).strftime("%Y-%m-%dT20:00")
    players = [world.browser(world.user()) for _ in range(20)]
    pages = at_once([lambda p=p: p.post("/matches/new", court_id=court, title="Same slot", starts_at=start,
                                        duration_min="60", capacity="10", court_cost="500").text for p in players])
    assert sum("Match created" in page for page in pages) == 1
    assert sum("already booked" in page for page in pages) == 19
    assert world.one("SELECT count(*) AS n FROM matches WHERE court_id = %s", court)["n"] == 1


def test_10_approvals_for_two_places(world):
    """The captain approves ten requests at once, but the team has room for two (BR-14)."""
    captain, players = world.user(), [world.user() for _ in range(10)]
    world.browser(captain).post("/teams/new", name="Busy FC", sport_id="1", city="İstanbul", max_members="3")
    team = world.one("SELECT team_id FROM teams WHERE captain_id = %s", captain)["team_id"]
    for player in players:
        world.conn.execute("INSERT INTO team_members (team_id, user_id) VALUES (%s, %s)", (team, player))
    pages = at_once([lambda p=p, b=world.browser(captain): b.post(f"/teams/{team}/approve/{p}").text
                     for p in players])
    assert sum("is now a member" in page for page in pages) == 2
    assert sum("the team is full" in page for page in pages) == 8
    count = "SELECT count(*) AS n FROM team_members WHERE team_id = %s AND status = %s"
    assert world.one(count, team, "active")["n"] == 3
    assert world.one(count, team, "pending")["n"] == 8


def test_deadlock_is_retried(world):
    """Two transactions lock the same two rows in opposite order. PostgreSQL
    cancels one of them; run_transaction runs it again and both succeed."""
    a, b = world.user(), world.user()
    both_have_first_lock, runs = Barrier(2), []

    def swap(first, second):
        tried = []

        def work(conn):
            runs.append(first)
            conn.execute("UPDATE users SET failed_login_count = failed_login_count + 1 WHERE user_id = %s", (first,))
            if not tried:
                tried.append(1)
                both_have_first_lock.wait(5)
            conn.execute("UPDATE users SET failed_login_count = failed_login_count + 1 WHERE user_id = %s", (second,))
        return lambda: db.run_transaction(work)

    at_once([swap(a, b), swap(b, a)])
    assert len(runs) == 3                                         # one of the two ran twice
    for user in (a, b):
        assert world.one("SELECT failed_login_count AS n FROM users WHERE user_id = %s", user)["n"] == 2


def test_retry_stops_after_three_times(app):
    runs = []

    def work(conn):
        runs.append(1)
        raise errors.SerializationFailure("again")
    with pytest.raises(errors.SerializationFailure):
        db.run_transaction(work)
    assert len(runs) == 4
