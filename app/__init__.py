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

    from .routes import bp
    app.register_blueprint(bp)

    return app
