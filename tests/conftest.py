"""Test setup (NFR-10): a disposable PostgreSQL database.

The database matchmakers_test is created from db/schema_m2.sql and
db/roles_m2.sql before the first test and dropped after the last one, so the
development database is never touched. The app connects as mm_app, as in
normal use. Every test makes its own users, courts and matches.
"""
import itertools
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from app import create_app, db

OWNER_URL = os.environ.get(
    "TEST_OWNER_URL", "postgresql://mm_owner:mm_owner_dev@127.0.0.1:5432/matchmakers")
TEST_DB = "matchmakers_test"
ROOT = Path(__file__).resolve().parent.parent
FOOTBALL, TENNIS = 1, 2
_number = itertools.count(1)


@pytest.fixture(scope="session")
def app():
    with psycopg.connect(OWNER_URL, autocommit=True) as server:
        server.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        server.execute(f"CREATE DATABASE {TEST_DB}")
        with psycopg.connect(make_conninfo(OWNER_URL, dbname=TEST_DB), autocommit=True) as conn:
            for name in ("schema_m2.sql", "roles_m2.sql"):
                conn.execute((ROOT / "db" / name).read_text(encoding="utf-8"))
            conn.execute("INSERT INTO sports (name, default_team_size) VALUES ('Football', 7), ('Tennis', 1)")
            conn.execute("INSERT INTO positions (sport_id, code, name) "
                         "VALUES (1, 'GK', 'Goalkeeper'), (1, 'FW', 'Forward'), (2, 'SP', 'Singles player')")
        app = create_app({
            "TESTING": True, "SECRET_KEY": "test", "DB_POOL_SIZE": 50,
            "PROPAGATE_EXCEPTIONS": False,      # show the error page as a visitor sees it
            "DATABASE_URL": make_conninfo(OWNER_URL, dbname=TEST_DB, user="mm_app", password="change-me"),
        })
        yield app
        db._pool.close()
        server.execute(f"DROP DATABASE {TEST_DB} WITH (FORCE)")


@pytest.fixture(scope="session")
def owner(app):
    """Owner connection for test data and for looking at the stored rows."""
    with psycopg.connect(make_conninfo(OWNER_URL, dbname=TEST_DB), autocommit=True,
                         row_factory=dict_row) as conn:
        yield conn


class World:
    """Creates test rows and logged-in browsers."""

    def __init__(self, app, conn):
        self.app, self.conn = app, conn

    def one(self, sql, *args):
        return self.conn.execute(sql, args).fetchone()

    def user(self, level=3, sport=FOOTBALL, role="player"):
        n = next(_number)
        uid = self.one("INSERT INTO users (email, password_hash, role) VALUES (%s, 'x', %s) "
                       "RETURNING user_id", f"user{n}@example.test", role)["user_id"]
        if role == "player":
            self.conn.execute("INSERT INTO player_profiles (user_id, first_name, last_name, birth_date, city) "
                              "VALUES (%s, 'Name', %s, '2000-01-01', 'İstanbul')", (uid, f"Surname{n}"))
            if level:
                self.conn.execute("INSERT INTO player_sports (user_id, sport_id, skill_level) "
                                  "VALUES (%s, %s, %s)", (uid, sport, level))
        return uid

    def court(self, sport=FOOTBALL):
        venue = self.one("INSERT INTO venues (name, city, district, status) "
                         "VALUES (%s, 'İstanbul', 'Kadıköy', 'verified') RETURNING venue_id",
                         f"Venue {next(_number)}")["venue_id"]
        return self.one("INSERT INTO courts (venue_id, sport_id, name) VALUES (%s, %s, 'Court 1') "
                        "RETURNING court_id", venue, sport)["court_id"]

    def match(self, organizer, capacity=10, days=3, court=None, levels=(None, None)):
        """A scheduled one-hour match; the organizer takes the first spot."""
        start = datetime.now(timezone.utc) + timedelta(days=days)
        with self.conn.transaction():
            match = self.one(
                "INSERT INTO matches (organizer_id, court_id, title, starts_at, ends_at, capacity, "
                "min_skill, max_skill, court_cost) VALUES (%s, %s, 'Test match', %s, %s, %s, %s, %s, 1000) "
                "RETURNING match_id", organizer, court or self.court(), start,
                start + timedelta(hours=1), capacity, *levels)["match_id"]
            self.conn.execute("INSERT INTO match_participants (match_id, user_id) VALUES (%s, %s)",
                              (match, organizer))
        return match

    def browser(self, user_id=None):
        """A test client; with user_id it is logged in as that user."""
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["account_csrf"] = "token"
            if user_id:
                session.update(user_id=user_id, session_version=1)
        return Browser(client)


class Browser:
    def __init__(self, client):
        self.client = client

    def get(self, url):
        return self.client.get(url)

    def post(self, url, **form):
        """Submit a form with its CSRF token and follow the redirect."""
        return self.client.post(url, data={"csrf_token": "token", **form}, follow_redirects=True)


@pytest.fixture
def world(app, owner):
    return World(app, owner)
