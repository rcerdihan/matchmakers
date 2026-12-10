"""MatchMakers Flask application (application factory).

Raw, parameterized SQL through psycopg 3 - no ORM.
"""
import os

from flask import Flask

from . import db


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        DATABASE_URL=os.environ.get(
            "DATABASE_URL", "postgresql://mm_app:change-me@localhost:5432/matchmakers"
        ),
    )
    if test_config:
        app.config.update(test_config)

    db.init_app(app)

    from . import catalog, messages, participation, routes, stats, teams, venues
    app.register_blueprint(routes.bp)
    app.register_blueprint(catalog.bp)
    app.register_blueprint(messages.bp)
    app.register_blueprint(teams.bp)
    app.register_blueprint(participation.bp)
    app.register_blueprint(stats.bp)
    app.register_blueprint(venues.bp)

    from .helpers import current_user

    @app.context_processor
    def inject_user():
        return {"me": current_user()}

    return app
