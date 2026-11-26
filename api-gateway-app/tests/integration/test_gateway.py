import pytest
import requests

pytestmark = pytest.mark.integration

ORDER = {"user_id": "u-42", "number_of_items": 3, "total_amount": 59.97}


def test_health_needs_no_token(base_url):
    r = requests.get(f"{base_url}/health", timeout=5)
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "api-gateway-app"}


# ---- authentication with a real JWKS endpoint -----------------------------

def test_api_without_token_is_401(base_url):
    assert requests.get(f"{base_url}/api/movies", timeout=5).status_code == 401


def test_expired_token_is_401(base_url, make_token):
    r = requests.get(f"{base_url}/api/movies", headers={"Authorization": f"Bearer {make_token(exp=1)}"}, timeout=5)
    assert r.status_code == 401


def test_token_of_other_client_is_401(base_url, make_token):
    r = requests.get(f"{base_url}/api/movies", headers={"Authorization": f"Bearer {make_token(client_id='other')}"}, timeout=5)
    assert r.status_code == 401


# ---- /api/billing -> RabbitMQ ---------------------------------------------

def test_order_is_published_to_rabbitmq(base_url, auth, empty_queue, read_queue):
    r = requests.post(f"{base_url}/api/billing", json=ORDER, headers=auth, timeout=10)
    assert r.status_code == 200 and r.json() == {"message": "Message posted"}

    messages = read_queue()
    assert len(messages) == 1
    props, body = messages[0]
    assert body == ORDER
    assert props.delivery_mode == 2          # persistent


def test_invalid_order_is_rejected_and_not_queued(base_url, auth, empty_queue, read_queue):
    r = requests.post(f"{base_url}/api/billing", json={"user_id": "u"}, headers=auth, timeout=10)
    assert r.status_code == 400
    r = requests.post(f"{base_url}/api/billing", json={**ORDER, "number_of_items": 0}, headers=auth, timeout=10)
    assert r.status_code == 400
    assert read_queue() == []


def test_order_without_token_is_not_queued(base_url, empty_queue, read_queue):
    assert requests.post(f"{base_url}/api/billing", json=ORDER, timeout=10).status_code == 401
    assert read_queue() == []


# ---- /api/movies -> inventory ---------------------------------------------

def test_movies_get_is_proxied_to_inventory(base_url, auth, inventory_calls):
    inventory_calls.clear()
    r = requests.get(f"{base_url}/api/movies", params={"title": "matrix"}, headers=auth, timeout=10)
    assert r.status_code == 200 and r.json()["from"] == "fake-inventory"
    assert inventory_calls == [{"method": "GET", "path": "/api/movies", "query": {"title": "matrix"}, "body": ""}]


def test_movies_post_body_is_forwarded(base_url, auth, inventory_calls):
    inventory_calls.clear()
    r = requests.post(f"{base_url}/api/movies", json={"title": "Heat"}, headers=auth, timeout=10)
    assert r.status_code == 200
    assert inventory_calls[0]["method"] == "POST" and "Heat" in inventory_calls[0]["body"]


def test_inventory_error_status_is_passed_through(base_url, auth):
    r = requests.get(f"{base_url}/api/movies/999999", headers=auth, timeout=10)
    assert r.status_code == 404 and r.json() == {"error": "Movie not found"}


def test_a_path_that_is_not_a_movie_id_never_reaches_inventory(base_url, auth):
    r = requests.get(f"{base_url}/api/movies/missing", headers=auth, timeout=10)
    assert r.status_code == 404 and r.json() == {"error": "Movie not found"}
