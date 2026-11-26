import json
from unittest.mock import MagicMock

import pika
import pytest

from app import routes

VALID = {"user_id": "u1", "number_of_items": 2, "total_amount": 15.5}


@pytest.fixture()
def publish(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr(routes, "publish_to_rabbitmq", mock)
    return mock


def post(client, headers, payload=None, **kw):
    return client.post("/api/billing", json=VALID if payload is None else payload, headers=headers, **kw)


def test_requires_token(client, publish):
    assert client.post("/api/billing", json=VALID).status_code == 401
    publish.assert_not_called()


def test_valid_order_is_published_as_received(client, auth_headers, publish):
    r = post(client, auth_headers)
    assert r.status_code == 200
    assert r.get_json() == {"message": "Message posted"}
    publish.assert_called_once()
    assert json.loads(publish.call_args.args[0]) == VALID


def test_content_type_must_be_json(client, auth_headers, publish):
    r = client.post("/api/billing", data="x", headers={**auth_headers, "Content-Type": "text/plain"})
    assert r.status_code == 400
    publish.assert_not_called()


@pytest.mark.parametrize("payload", [[1, 2], "text", 5, None])
def test_body_must_be_object(client, auth_headers, publish, payload):
    r = client.post("/api/billing", data=json.dumps(payload), headers={**auth_headers, "Content-Type": "application/json"})
    assert r.status_code == 400
    publish.assert_not_called()


def test_malformed_json(client, auth_headers, publish):
    r = client.post("/api/billing", data="{bad", headers={**auth_headers, "Content-Type": "application/json"})
    assert r.status_code == 400


@pytest.mark.parametrize("field", ["user_id", "number_of_items", "total_amount"])
def test_missing_field(client, auth_headers, publish, field):
    payload = {k: v for k, v in VALID.items() if k != field}
    r = post(client, auth_headers, payload)
    assert r.status_code == 400
    assert field in r.get_json()["error"]
    publish.assert_not_called()


@pytest.mark.parametrize(
    "overrides",
    [
        {"number_of_items": 0},
        {"number_of_items": -1},
        {"number_of_items": "abc"},
        {"number_of_items": None},
        {"total_amount": -0.01},
        {"total_amount": "abc"},
        {"total_amount": None},
    ],
)
def test_invalid_numbers(client, auth_headers, publish, overrides):
    r = post(client, auth_headers, {**VALID, **overrides})
    assert r.status_code == 400
    publish.assert_not_called()


def test_zero_amount_is_allowed(client, auth_headers, publish):
    assert post(client, auth_headers, {**VALID, "total_amount": 0}).status_code == 200


def test_numeric_strings_are_accepted(client, auth_headers, publish):
    assert post(client, auth_headers, {**VALID, "number_of_items": "3", "total_amount": "9.5"}).status_code == 200


@pytest.mark.parametrize("error", [pika.exceptions.AMQPConnectionError("down"), OSError("dns")])
def test_rabbitmq_down_returns_503(client, auth_headers, publish, error):
    publish.side_effect = error
    r = post(client, auth_headers)
    assert r.status_code == 503
    assert r.get_json() == {"error": "Billing queue unavailable"}


def test_get_not_allowed(client, auth_headers):
    assert client.get("/api/billing", headers=auth_headers).status_code == 405


# ---- publish_to_rabbitmq itself -------------------------------------------

def test_publish_uses_confirms_durable_queue_and_closes(monkeypatch):
    channel = MagicMock()
    connection = MagicMock()
    connection.channel.return_value = channel
    connection.is_open = True
    monkeypatch.setattr(routes.pika, "BlockingConnection", lambda params: connection)

    routes.publish_to_rabbitmq(b'{"a":1}')

    channel.queue_declare.assert_called_once_with(queue="billing_queue", durable=True)
    channel.confirm_delivery.assert_called_once()
    kw = channel.basic_publish.call_args.kwargs
    assert kw["routing_key"] == "billing_queue" and kw["body"] == b'{"a":1}'
    assert kw["properties"].delivery_mode == 2 and kw["mandatory"] is True
    connection.close.assert_called_once()


def test_publish_closes_connection_on_failure(monkeypatch):
    channel = MagicMock()
    channel.basic_publish.side_effect = pika.exceptions.UnroutableError([])
    connection = MagicMock()
    connection.channel.return_value = channel
    connection.is_open = True
    monkeypatch.setattr(routes.pika, "BlockingConnection", lambda params: connection)

    with pytest.raises(pika.exceptions.UnroutableError):
        routes.publish_to_rabbitmq(b"x")
    connection.close.assert_called_once()
