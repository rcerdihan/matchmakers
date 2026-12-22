"""MatchMakers Flask application (application factory).

Raw, parameterized SQL through psycopg 3 - no ORM.
"""
import os
import secrets

import psycopg
from flask import Flask, abort, g, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException

from . import db
from .helpers import CsrfForms, current_user

# Pages a guest may open: sports, venues and upcoming matches (NFR-02).
# Every other page sends an anonymous visitor to /login.
PUBLIC_ENDPOINTS = {
    None, "static", "accounts.register", "accounts.login",
    "accounts.forgot", "accounts.reset_password",
    "main.index", "main.matches", "venues.find_matches", "play.match_page",
    "venues.venue_list", "venues.venue_page", "venues.popular_venues", "venues.court_prices",
    "catalog.sports", "catalog.sport_page",
}
ERROR_TEXTS = {
    400: ("Request not accepted", "The form has expired or a value is not valid. "
                                  "Go back, reload the page and try again."),
    403: ("Not allowed", "Your account does not have permission for this page."),
    404: ("Page not found", "The address is wrong, or the item was deleted."),
    405: ("Not possible", "This address cannot be opened directly. Use the buttons on the pages."),
    429: ("Too many requests", "Please wait a few minutes and try again."),
    500: ("Something went wrong", "Nothing was saved. Please try again."),
    503: ("Not available right now", "The database did not answer. Please try again in a minute."),
}


def error_page(code):
    """Custom error page: a clear message, never a stack trace (NFR-07)."""
    if code >= 500:
        g.me = None                     # do not query the database again for the menu
    title, text = ERROR_TEXTS.get(code, ("Request failed", "Please try again."))
    return render_template("error.html", code=code, title=title, text=text), code


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", secrets.token_hex(32)),
        SESSION_COOKIE_SAMESITE="Lax",
        RATELIMIT_STORAGE_URI=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
        SMTP_HOST=os.environ.get("SMTP_HOST", "localhost"),
        SMTP_PORT=int(os.environ.get("SMTP_PORT", "1025")),
        SMTP_FROM=os.environ.get("SMTP_FROM", "no-reply@matchmakers.test"),
        SMTP_USERNAME=os.environ.get("SMTP_USERNAME"),
        SMTP_PASSWORD=os.environ.get("SMTP_PASSWORD"),
        SMTP_STARTTLS=os.environ.get("SMTP_STARTTLS", "0") == "1",
        RESET_BASE_URL=os.environ.get("RESET_BASE_URL", "http://localhost:5000"),
        DATABASE_URL=os.environ.get(
            "DATABASE_URL", "postgresql://mm_app:change-me@localhost:5432/matchmakers"
        ),
    )
    if test_config:
        app.config.update(test_config)

    from .rate_limits import limiter
    limiter.init_app(app)
    db.init_app(app)
    app.jinja_env.add_extension(CsrfForms)

    from . import accounts, catalog, lineup, messages, participation, routes, stats, teams, venues
    app.register_blueprint(accounts.bp)
    app.register_blueprint(routes.bp)
    app.register_blueprint(catalog.bp)
    app.register_blueprint(messages.bp)
    app.register_blueprint(teams.bp)
    app.register_blueprint(participation.bp)
    app.register_blueprint(stats.bp)
    app.register_blueprint(lineup.bp)
    app.register_blueprint(venues.bp)

    @app.before_request
    def require_login():
        if request.endpoint not in PUBLIC_ENDPOINTS and current_user() is None:
            if request.endpoint in {"accounts.admin_users", "accounts.manage_user"}:
                abort(403)
            return redirect(url_for("accounts.login"))

    app.before_request(accounts.validate_form_token)      # every POST needs the token (NFR-01)

    @app.after_request
    def reset_privacy(response):
        if request.endpoint == "accounts.reset_password":
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.context_processor
    def inject_user():
        return {"me": current_user()}

    @app.errorhandler(HTTPException)
    def http_error(err):
        return error_page(err.code)

    @app.errorhandler(psycopg.DataError)
    def bad_value(err):
        """For example an id in the address that is larger than the column type."""
        return error_page(400)

    @app.errorhandler(psycopg.OperationalError)
    def database_unavailable(err):
        """Connection lost, no free connection, or the 5 s statement timeout."""
        app.logger.error("database unavailable: %s", err)
        return error_page(503)

    return app
