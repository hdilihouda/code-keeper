import json
from unittest.mock import MagicMock

import pytest
import requests

from app import routes

BASE = "http://inventory.test:8080/api/movies"


def fake_response(status=200, content=b'{"ok":true}', headers=None):
    resp = MagicMock()
    resp.status_code = status
    resp.content = content
    resp.json.side_effect = lambda: json.loads(content)
    resp.raw.headers.items.return_value = list((headers or {"Content-Type": "application/json"}).items())
    return resp


@pytest.fixture()
def upstream(monkeypatch):
    mock = MagicMock(return_value=fake_response())
    monkeypatch.setattr(routes.requests, "request", mock)
    return mock


def test_requires_token(client, upstream):
    assert client.get("/api/movies").status_code == 401
    upstream.assert_not_called()


def test_get_collection_is_proxied(client, auth_headers, upstream):
    r = client.get("/api/movies", headers=auth_headers)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    kw = upstream.call_args.kwargs
    assert kw["method"] == "GET" and kw["url"] == BASE
    assert kw["allow_redirects"] is False and kw["timeout"] == 10


def test_sub_path_and_query_string_are_forwarded(client, auth_headers, upstream):
    client.get("/api/movies/5?title=matrix", headers=auth_headers)
    kw = upstream.call_args.kwargs
    assert kw["url"] == f"{BASE}/5"
    assert dict(kw["params"]) == {"title": "matrix"}


def test_post_body_is_forwarded(client, auth_headers, upstream):
    client.post("/api/movies", json={"title": "Heat"}, headers=auth_headers)
    kw = upstream.call_args.kwargs
    assert kw["method"] == "POST"
    assert b"Heat" in kw["data"]


@pytest.mark.parametrize("method,path", [("PUT", "/api/movies/3"), ("DELETE", "/api/movies/3"), ("DELETE", "/api/movies")])
def test_other_methods(client, auth_headers, upstream, method, path):
    r = client.open(path, method=method, json={"title": "x"}, headers=auth_headers)
    assert r.status_code == 200
    assert upstream.call_args.kwargs["method"] == method


def test_put_on_collection_not_allowed(client, auth_headers, upstream):
    assert client.put("/api/movies", headers=auth_headers).status_code == 405


def test_host_header_not_forwarded(client, auth_headers, upstream):
    client.get("/api/movies", headers=auth_headers)
    sent = {k.lower() for k in upstream.call_args.kwargs["headers"]}
    assert "host" not in sent


def test_upstream_status_and_body_are_passed_through(client, auth_headers, upstream):
    upstream.return_value = fake_response(404, b'{"error":"Movie not found"}')
    r = client.get("/api/movies/99", headers=auth_headers)
    assert r.status_code == 404 and r.get_json() == {"error": "Movie not found"}


def test_hop_by_hop_headers_are_dropped(client, auth_headers, upstream):
    upstream.return_value = fake_response(
        headers={"Content-Type": "application/json", "Transfer-Encoding": "chunked", "Content-Length": "999", "X-Custom": "1"}
    )
    r = client.get("/api/movies", headers=auth_headers)
    assert r.headers["X-Custom"] == "1"
    assert r.headers.get("Transfer-Encoding") is None
    assert r.headers["Content-Length"] != "999"


@pytest.mark.parametrize("error", [requests.exceptions.ConnectionError("x"), requests.exceptions.Timeout("t")])
def test_inventory_down_returns_503(client, auth_headers, upstream, error):
    upstream.side_effect = error
    r = client.get("/api/movies", headers=auth_headers)
    assert r.status_code == 503
    assert r.get_json() == {"error": "Inventory service unavailable"}


@pytest.mark.parametrize("path", ["/api/movies/abc", "/api/movies/1/../../admin", "/api/movies/5/reviews", "/api/movies/-1"])
def test_only_a_movie_id_reaches_inventory(client, auth_headers, upstream, path):
    r = client.get(path, headers=auth_headers)
    assert r.status_code == 404
    upstream.assert_not_called()


def test_upstream_body_is_returned_as_json(client, auth_headers, upstream):
    upstream.return_value = fake_response(content=b'{"title":"<script>alert(1)</script>"}', headers={"Content-Type": "text/html"})
    r = client.get("/api/movies/1", headers=auth_headers)
    assert r.mimetype == "application/json"
    assert r.get_json() == {"title": "<script>alert(1)</script>"}


def test_non_json_upstream_answer_is_a_502(client, auth_headers, upstream):
    upstream.return_value = fake_response(content=b"<html>oops</html>", headers={"Content-Type": "text/html"})
    r = client.get("/api/movies", headers=auth_headers)
    assert r.status_code == 502
    assert r.get_json() == {"error": "Invalid response from inventory service"}
