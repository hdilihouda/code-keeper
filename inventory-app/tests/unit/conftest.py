"""Unit-test fixtures: real Flask app + routes, but SQLite in memory (no Postgres)."""
import pytest
from flask import Flask

from app import db
from app.routes import inventory_bp


@pytest.fixture()
def flask_app():
    flask_app = Flask(__name__)
    flask_app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI="sqlite+pysqlite:///:memory:",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
    )
    db.init_app(flask_app)
    flask_app.register_blueprint(inventory_bp)

    with flask_app.app_context():
        from app import models  # noqa: F401

        db.create_all()

    yield flask_app

    with flask_app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(flask_app):
    return flask_app.test_client()


@pytest.fixture()
def make_movie(flask_app):
    """Insert a movie straight into the DB and return its dict."""
    from app.models import Movie

    def _make(title="Inception", description="Dreams within dreams"):
        with flask_app.app_context():
            movie = Movie(title=title, description=description)
            db.session.add(movie)
            db.session.commit()
            return movie.to_dict()

    return _make