import pytest
from sqlalchemy.exc import IntegrityError

from app import db
from app.models import Movie


def test_to_dict_returns_all_fields(flask_app):
    with flask_app.app_context():
        movie = Movie(title="Alien", description="In space...")
        db.session.add(movie)
        db.session.commit()

        assert movie.to_dict() == {
            "id": movie.id,
            "title": "Alien",
            "description": "In space...",
        }


def test_description_is_optional(flask_app):
    with flask_app.app_context():
        movie = Movie(title="No description")
        db.session.add(movie)
        db.session.commit()

        assert movie.to_dict()["description"] is None


def test_title_is_required(flask_app):
    with flask_app.app_context():
        db.session.add(Movie(description="no title"))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_ids_autoincrement(flask_app):
    with flask_app.app_context():
        first, second = Movie(title="A"), Movie(title="B")
        db.session.add_all([first, second])
        db.session.commit()

        assert second.id == first.id + 1


def test_tablename():
    assert Movie.__tablename__ == "movies"