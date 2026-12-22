"""Rules that the database itself enforces (NFR-03, NFR-06)."""
from datetime import timedelta

import psycopg
import pytest
from psycopg import errors

from app import db


def refused(error, sql, *args):
    with pytest.raises(error):
        db.execute(sql, args)


def test_email_is_unique_ignoring_case(world):
    email = world.one("SELECT email FROM users WHERE user_id = %s", world.user())["email"]
    refused(errors.UniqueViolation,
            "INSERT INTO users (email, password_hash) VALUES (%s, 'x') RETURNING user_id", email.upper())


@pytest.mark.parametrize("level", [0, 6])
def test_skill_level_is_1_to_5(world, level):
    refused(errors.CheckViolation, "INSERT INTO player_sports (user_id, sport_id, skill_level) "
            "VALUES (%s, 1, %s) RETURNING user_id", world.user(level=None), level)


def test_preferred_position_belongs_to_the_sport(world):
    refused(errors.ForeignKeyViolation, "UPDATE player_sports SET preferred_position_id = 3 "
            "WHERE user_id = %s RETURNING user_id", world.user())


def test_court_cannot_be_booked_twice(world):
    court = world.court()
    first = world.match(world.user(), court=court)
    row = world.one("SELECT starts_at FROM matches WHERE match_id = %s", first)
    insert = ("INSERT INTO matches (organizer_id, court_id, title, starts_at, ends_at, capacity, court_cost) "
              "VALUES (%s, %s, 'Clash', %s, %s, 10, 0) RETURNING match_id")
    half_past = row["starts_at"] + timedelta(minutes=30)
    refused(errors.ExclusionViolation, insert, world.user(), court, half_past, half_past + timedelta(hours=1))


def test_capacity_is_never_exceeded(world):
    match = world.match(world.user(), capacity=2)
    insert = ("INSERT INTO match_participants (match_id, user_id, guest_count) "
              "VALUES (%s, %s, %s) RETURNING user_id")
    refused(psycopg.Error, insert, match, world.user(), 1)
    assert db.execute(insert, (match, world.user(), 0))
    refused(psycopg.Error, insert, match, world.user(), 0)


def test_team_name_is_unique_with_turkish_letters(world):
    world.browser(world.user()).post("/teams/new", name="IŞIKLI İdman", sport_id="1", city="İstanbul",
                                     max_members="10")
    insert = ("WITH t AS (INSERT INTO teams (name, sport_id, captain_id, city) VALUES (%s, %s, %s, 'İstanbul') "
              "RETURNING team_id, captain_id) INSERT INTO team_members (team_id, user_id, status, joined_at) "
              "SELECT team_id, captain_id, 'active', now() FROM t RETURNING team_id")
    for name in ("ışıklı idman", "Işıklı İdman", "IŞIKLI IDMAN"):
        refused(errors.UniqueViolation, insert, name, 1, world.user())
    assert db.execute(insert, ("ışıklı idman", 2, world.user()))          # another sport is fine


def test_captain_cannot_leave_the_team(world):
    captain = world.user()
    world.browser(captain).post("/teams/new", name="Captain team", sport_id="1", city="İstanbul", max_members="10")
    refused(psycopg.Error, "UPDATE team_members SET status = 'left', ended_at = now() "
            "WHERE user_id = %s RETURNING team_id", captain)


def test_app_role_has_least_privilege(world):
    match = world.match(world.user())
    refused(errors.InsufficientPrivilege, "CREATE TABLE hack (id int)")
    refused(errors.InsufficientPrivilege, "DROP TABLE messages")
    refused(errors.InsufficientPrivilege, "UPDATE matches SET confirmed_count = 0 WHERE match_id = %s", match)


def test_fee_is_computed_by_the_database(world):
    match = world.match(world.user(), capacity=7)
    assert world.one("SELECT fee_per_player FROM matches WHERE match_id = %s", match)["fee_per_player"] == 143
