"""Guest access, login and admin checks, CSRF tokens and error pages
(NFR-01, NFR-02, NFR-07)."""
import re

import psycopg
import pytest

from app import routes

GUEST_PAGES = ["/matches", "/matches/find", "/matches/find?searched=1&sport_id=1&level=3", "/venues",
               "/venues/popular", "/venues/prices", "/sports", "/sports/1", "/login", "/register"]
PLAYER_PAGES = ["/me/profile", "/me/sports", "/me/matches", "/me/stats", "/me/organized", "/me/teams",
                "/me/messages", "/teams", "/teams/for-me", "/teams/new", "/players", "/venues/new"]
ADMIN_PAGES = ["/admin/venues", "/sports/demand", "/admin/database"]
POST_FORM = re.compile(r'<form\b[^>]*method="post"[^>]*>(.*?)</form>', re.S | re.I)


@pytest.mark.parametrize("url", GUEST_PAGES)
def test_guest_can_open_public_pages(world, url):
    assert world.browser().get(url).status_code == 200


def test_start_page_opens_the_matches(world):
    for browser in (world.browser(), world.browser(world.user())):
        response = browser.get("/")
        assert response.status_code == 302 and response.location == "/matches"


@pytest.mark.parametrize("url", PLAYER_PAGES + ADMIN_PAGES)
def test_guest_is_sent_to_login(world, url):
    response = world.browser().get(url)
    assert response.status_code == 302 and response.location == "/login"


@pytest.mark.parametrize("url", GUEST_PAGES[:-2] + PLAYER_PAGES)
def test_player_can_open_all_player_pages(world, url):
    assert world.browser(world.user()).get(url).status_code == 200


@pytest.mark.parametrize("url", ADMIN_PAGES)
def test_admin_pages_are_403_for_players(world, url):
    assert world.browser(world.user()).get(url).status_code == 403
    assert world.browser(world.user(role="admin")).get(url).status_code == 200


def test_guest_sees_no_names_on_a_match(world):
    organizer = world.user()
    match = world.match(organizer)
    name = world.one("SELECT last_name FROM player_profiles WHERE user_id = %s", organizer)["last_name"]
    guest = world.browser().get(f"/matches/{match}").text
    assert "Test match" in guest and "Player 1" in guest
    assert name not in guest and "<form" not in guest
    assert name in world.browser(world.user()).get(f"/matches/{match}").text


def test_guest_cannot_join(world):
    match = world.match(world.user())
    world.browser().post(f"/matches/{match}/join", guest_count="0")
    assert world.one("SELECT confirmed_count FROM matches WHERE match_id = %s", match)["confirmed_count"] == 1


def test_post_without_token_is_refused(world):
    player = world.browser(world.user())
    match = world.match(world.user())
    response = player.client.post(f"/matches/{match}/join", data={"guest_count": "0"})
    assert response.status_code == 400 and "Request not accepted" in response.text
    assert world.one("SELECT confirmed_count FROM matches WHERE match_id = %s", match)["confirmed_count"] == 1


def test_every_post_form_has_a_token(world):
    captain, admin = world.user(), world.user(role="admin")
    match = world.match(captain)
    venue = world.one("SELECT max(venue_id) AS id FROM venues")["id"]
    world.browser(captain).post("/teams/new", name="Token team", sport_id="1", city="İstanbul", max_members="10")
    team = world.one("SELECT max(team_id) AS id FROM teams")["id"]
    forms = 0
    for user, urls in ((captain, PLAYER_PAGES + [f"/matches/{match}", f"/matches/{match}/edit",
                                                 f"/matches/{match}/room", f"/teams/{team}",
                                                 f"/teams/{team}/room", f"/venues/{venue}"]),
                       (admin, ADMIN_PAGES + ["/sports", "/sports/1", "/teams", f"/teams/{team}", "/venues/prices",
                                              f"/venues/{venue}", f"/admin/venues/{venue}/edit"])):
        for url in urls:
            page = world.browser(user).get(url)
            assert page.status_code == 200, url
            for form in POST_FORM.findall(page.text):
                forms += 1
                assert form.count('name="csrf_token" value="token"') == 1, url
    assert forms > 40


def test_error_pages(world):
    player = world.browser(world.user())
    for url, code, text in (("/no-such-page", 404, "Page not found"),
                            ("/matches/999999999", 404, "Page not found"),
                            ("/matches?sport_id=99999999", 400, "Request not accepted"),
                            ("/logout", 405, "Not possible")):
        response = player.get(url)
        assert response.status_code == code and text in response.text, url


@pytest.mark.parametrize("error, code, text", [
    (psycopg.OperationalError("server closed the connection"), 503, "Not available right now"),
    (RuntimeError("secret detail"), 500, "Something went wrong")])
def test_failures_show_no_stack_trace(world, monkeypatch, error, code, text):
    def fail(*args):
        raise error
    monkeypatch.setattr(routes, "query", fail)
    response = world.browser().get("/matches")
    assert response.status_code == code and text in response.text
    assert "Traceback" not in response.text and str(error) not in response.text
