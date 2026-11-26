import pytest
from sqlalchemy import text

pytestmark = pytest.mark.integration


def test_health_checks_real_database(api):
    response = api.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "inventory-app"}


def test_movies_table_exists_with_expected_columns(db_engine, api):
    with db_engine.connect() as conn:
        columns = {
            row[0]: row[1]
            for row in conn.execute(
                text(
                    "SELECT column_name, is_nullable FROM information_schema.columns "
                    "WHERE table_name = 'movies'"
                )
            )
        }

    assert columns == {"id": "NO", "title": "NO", "description": "YES"}


def test_created_movie_is_written_to_postgres(api, db_engine):
    created = api.post("/api/movies", json={"title": "Dune", "description": "Spice"}).json()

    with db_engine.connect() as conn:
        row = conn.execute(
            text("SELECT title, description FROM movies WHERE id = :id"), {"id": created["id"]}
        ).one()

    assert tuple(row) == ("Dune", "Spice")


def test_full_crud_lifecycle(api):
    created = api.post("/api/movies", json={"title": "Alien", "description": "v1"})
    assert created.status_code == 201
    movie_id = created.json()["id"]

    assert api.get(f"/api/movies/{movie_id}").json()["title"] == "Alien"

    updated = api.put(f"/api/movies/{movie_id}", json={"title": "Aliens", "description": "v2"})
    assert updated.status_code == 200
    assert api.get(f"/api/movies/{movie_id}").json() == {
        "id": movie_id,
        "title": "Aliens",
        "description": "v2",
    }

    assert api.delete(f"/api/movies/{movie_id}").status_code == 200
    assert api.get(f"/api/movies/{movie_id}").status_code == 404


def test_delete_removes_row_from_postgres(api, db_engine):
    movie_id = api.post("/api/movies", json={"title": "Gone"}).json()["id"]

    api.delete(f"/api/movies/{movie_id}")

    with db_engine.connect() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM movies WHERE id = :id"), {"id": movie_id}
        ).scalar_one()
    assert count == 0


def test_title_search_uses_postgres_ilike(api):
    for title in ("The Matrix", "Matrix Reloaded", "Alien"):
        api.post("/api/movies", json={"title": title})

    response = api.get("/api/movies", params={"title": "matrix"})

    assert response.status_code == 200
    assert {m["title"] for m in response.json()} == {"The Matrix", "Matrix Reloaded"}


def test_delete_all(api):
    for title in ("A", "B", "C"):
        api.post("/api/movies", json={"title": title})

    response = api.delete("/api/movies")

    assert response.status_code == 200
    assert "3" in response.json()["message"]
    assert api.get("/api/movies").json() == []


def test_unicode_and_long_text_round_trip(api):
    description = "é" * 5000  # Text column, not limited to 255
    created = api.post("/api/movies", json={"title": "Amélie 映画", "description": description})

    fetched = api.get(f"/api/movies/{created.json()['id']}").json()

    assert fetched["title"] == "Amélie 映画"
    assert fetched["description"] == description


def test_title_longer_than_255_chars_is_rejected_by_database(api):
    response = api.post("/api/movies", json={"title": "x" * 300})

    assert response.status_code >= 400
    assert api.get("/api/movies").json() == []


def test_validation_errors_over_http(api):
    assert api.post("/api/movies", json={}).status_code == 400
    assert api.get("/api/movies/999999").status_code == 404
    assert api.put("/api/movies/999999", json={"title": "x"}).status_code == 404