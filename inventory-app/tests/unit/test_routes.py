from unittest import mock

import pytest

from app import db


# ---------------------------------------------------------------- /health
def test_health_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "service": "inventory-app"}


def test_health_returns_503_when_db_is_down(client):
    with mock.patch.object(db.session, "execute", side_effect=Exception("db down")):
        response = client.get("/health")

    assert response.status_code == 503
    assert response.get_json() == {"status": "unavailable", "service": "inventory-app"}


# ---------------------------------------------------------- GET /api/movies
def test_list_movies_empty(client):
    response = client.get("/api/movies")

    assert response.status_code == 200
    assert response.get_json() == []


def test_list_movies_returns_all(client, make_movie):
    make_movie("Alien")
    make_movie("Heat")

    response = client.get("/api/movies")

    assert response.status_code == 200
    assert {m["title"] for m in response.get_json()} == {"Alien", "Heat"}


def test_list_movies_filter_by_title_is_case_insensitive_and_partial(client, make_movie):
    make_movie("The Matrix")
    make_movie("Matrix Reloaded")
    make_movie("Alien")

    response = client.get("/api/movies?title=mAtRiX")

    assert response.status_code == 200
    assert {m["title"] for m in response.get_json()} == {"The Matrix", "Matrix Reloaded"}


def test_list_movies_filter_without_match(client, make_movie):
    make_movie("Alien")

    assert client.get("/api/movies?title=zzz").get_json() == []


def test_trailing_slash_is_accepted(client):
    assert client.get("/api/movies/").status_code == 200


# --------------------------------------------------------- POST /api/movies
def test_create_movie(client):
    response = client.post("/api/movies", json={"title": "Dune", "description": "Spice"})

    assert response.status_code == 201
    body = response.get_json()
    assert body["title"] == "Dune"
    assert body["description"] == "Spice"
    assert isinstance(body["id"], int)


def test_create_movie_defaults_description_to_empty_string(client):
    response = client.post("/api/movies", json={"title": "Dune"})

    assert response.status_code == 201
    assert response.get_json()["description"] == ""


def test_created_movie_is_persisted(client):
    movie_id = client.post("/api/movies", json={"title": "Dune"}).get_json()["id"]

    assert client.get(f"/api/movies/{movie_id}").get_json()["title"] == "Dune"


@pytest.mark.parametrize(
    "payload",
    [{}, {"description": "no title"}, {"title": ""}, {"title": None}],
)
def test_create_movie_requires_title(client, payload):
    response = client.post("/api/movies", json=payload)

    assert response.status_code == 400
    assert response.get_json() == {"error": "Movie title is required"}


def test_create_movie_rejects_non_json_body(client):
    response = client.post("/api/movies", data="not json", content_type="text/plain")

    assert response.status_code == 400


def test_create_movie_rejects_json_that_is_not_an_object(client):
    response = client.post("/api/movies", json=["Dune"])

    assert response.status_code == 400


# ------------------------------------------------------- DELETE /api/movies
def test_delete_all_movies(client, make_movie):
    make_movie("A")
    make_movie("B")

    response = client.delete("/api/movies")

    assert response.status_code == 200
    assert response.get_json() == {"message": "Successfully deleted all 2 movies."}
    assert client.get("/api/movies").get_json() == []


def test_delete_all_movies_when_empty(client):
    response = client.delete("/api/movies")

    assert response.status_code == 200
    assert "0 movies" in response.get_json()["message"]


# ----------------------------------------------------- GET /api/movies/<id>
def test_get_movie_by_id(client, make_movie):
    movie = make_movie("Alien", "In space")

    response = client.get(f"/api/movies/{movie['id']}")

    assert response.status_code == 200
    assert response.get_json() == movie


def test_get_movie_not_found(client):
    response = client.get("/api/movies/999")

    assert response.status_code == 404
    assert response.get_json() == {"error": "Movie not found"}


def test_non_integer_id_is_404(client):
    assert client.get("/api/movies/abc").status_code == 404


# ----------------------------------------------------- PUT /api/movies/<id>
def test_update_title_and_description(client, make_movie):
    movie = make_movie("Old", "old desc")

    response = client.put(
        f"/api/movies/{movie['id']}", json={"title": "New", "description": "new desc"}
    )

    assert response.status_code == 200
    assert response.get_json() == {"id": movie["id"], "title": "New", "description": "new desc"}


def test_partial_update_keeps_other_fields(client, make_movie):
    movie = make_movie("Keep", "old desc")

    response = client.put(f"/api/movies/{movie['id']}", json={"description": "changed"})

    assert response.status_code == 200
    assert response.get_json()["title"] == "Keep"
    assert response.get_json()["description"] == "changed"


def test_update_can_clear_description(client, make_movie):
    movie = make_movie("T", "desc")

    response = client.put(f"/api/movies/{movie['id']}", json={"description": None})

    assert response.status_code == 200
    assert response.get_json()["description"] is None


def test_update_rejects_empty_title(client, make_movie):
    movie = make_movie("T")

    response = client.put(f"/api/movies/{movie['id']}", json={"title": ""})

    assert response.status_code == 400
    assert response.get_json() == {"error": "Movie title is required"}
    assert client.get(f"/api/movies/{movie['id']}").get_json()["title"] == "T"


@pytest.mark.parametrize("payload", [{}, [], "text"])
def test_update_rejects_invalid_payload(client, make_movie, payload):
    movie = make_movie("T")

    response = client.put(f"/api/movies/{movie['id']}", json=payload)

    assert response.status_code == 400
    assert response.get_json() == {"error": "Invalid payload"}


def test_update_movie_not_found(client):
    response = client.put("/api/movies/999", json={"title": "x"})

    assert response.status_code == 404


# -------------------------------------------------- DELETE /api/movies/<id>
def test_delete_movie(client, make_movie):
    movie = make_movie("Bye")

    response = client.delete(f"/api/movies/{movie['id']}")

    assert response.status_code == 200
    assert response.get_json() == {
        "message": f"Movie with ID {movie['id']} deleted successfully."
    }
    assert client.get(f"/api/movies/{movie['id']}").status_code == 404

def test_delete_only_removes_target(client, make_movie):
    keep = make_movie("Keep")
    gone = make_movie("Gone")

    client.delete(f"/api/movies/{gone['id']}")

    assert [m["id"] for m in client.get("/api/movies").get_json()] == [keep["id"]]

def test_delete_movie_not_found(client):
    assert client.delete("/api/movies/999").status_code == 404