import json
import signal
from decimal import Decimal
from unittest.mock import MagicMock

import pika
import pytest
from sqlalchemy.exc import OperationalError

from app import consumer
from app.models import Order


def body(**overrides):
    data = {"user_id": 7, "number_of_items": "3", "total_amount": 19.99}
    data.update(overrides)
    return json.dumps(data).encode()


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(consumer.time, "sleep", lambda _s: None)


# ---- process_message ------------------------------------------------------

def test_valid_message_is_stored_and_acked(session, channel, method):
    consumer.process_message(channel, method, None, body())

    order = session.add.call_args.args[0]
    assert isinstance(order, Order)
    assert order.user_id == "7"                      # coerced to str
    assert order.number_of_items == 3                # coerced to int
    assert order.total_amount == Decimal("19.99")    # no float rounding
    session.commit.assert_called_once()
    channel.basic_ack.assert_called_once_with(delivery_tag=42)
    channel.basic_nack.assert_not_called()
    session.close.assert_called_once()


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        json.dumps({"user_id": 1, "total_amount": 5}).encode(),            # missing field
        body(number_of_items="abc"),                                        # bad int
        body(total_amount="abc"),                                           # bad decimal
    ],
)
def test_bad_message_is_rejected_without_requeue(session, channel, method, raw):
    consumer.process_message(channel, method, None, raw)

    session.add.assert_not_called()
    session.rollback.assert_called_once()
    channel.basic_nack.assert_called_once_with(delivery_tag=42, requeue=False)
    channel.basic_ack.assert_not_called()
    session.close.assert_called_once()


def test_database_down_requeues_message(session, channel, method):
    session.commit.side_effect = OperationalError("stmt", {}, Exception("db down"))

    consumer.process_message(channel, method, None, body())

    session.rollback.assert_called_once()
    channel.basic_nack.assert_called_once_with(delivery_tag=42, requeue=True)
    channel.basic_ack.assert_not_called()
    session.close.assert_called_once()


def test_other_database_error_is_not_requeued(session, channel, method):
    session.commit.side_effect = RuntimeError("constraint")

    consumer.process_message(channel, method, None, body())

    channel.basic_nack.assert_called_once_with(delivery_tag=42, requeue=False)


# ---- init_db ---------------------------------------------------------------

def test_init_db_retries_until_database_is_ready(monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    calls = {"n": 0}

    def create_all(bind):
        calls["n"] += 1
        if calls["n"] < 3:
            raise SQLAlchemyError("not ready")

    monkeypatch.setattr(consumer, "ensure_database", lambda: False)
    monkeypatch.setattr(consumer.Base.metadata, "create_all", create_all)
    consumer.init_db()
    assert calls["n"] == 3


def test_init_db_creates_the_database_before_the_tables(monkeypatch):
    order = []
    monkeypatch.setattr(consumer, "ensure_database", lambda: order.append("database") or True)
    monkeypatch.setattr(consumer.Base.metadata, "create_all", lambda bind: order.append("tables"))

    consumer.init_db()

    assert order == ["database", "tables"]


# ---- SIGTERM / health ------------------------------------------------------

def test_sigterm_handler_raises_keyboard_interrupt():
    with pytest.raises(KeyboardInterrupt):
        consumer.stop_on_sigterm(signal.SIGTERM, None)


def test_health_endpoint_reflects_readiness(monkeypatch):
    captured = {}

    class FakeThread:
        def __init__(self, target, kwargs, daemon):
            captured["app_run"] = target
            captured["app"] = target.__self__

        def start(self):
            pass

    monkeypatch.setattr(consumer, "Thread", FakeThread)
    consumer.start_health_server()
    client = captured["app"].test_client()

    monkeypatch.setattr(consumer, "SERVICE_READY", False)
    r = client.get("/health")
    assert r.status_code == 503 and r.get_json()["status"] == "starting"

    monkeypatch.setattr(consumer, "SERVICE_READY", True)
    r = client.get("/health")
    assert r.status_code == 200
    assert r.get_json() == {"status": "ok", "service": "billing-app"}


# ---- start_consumer --------------------------------------------------------

def test_start_consumer_declares_queue_and_consumes(monkeypatch):
    monkeypatch.setattr(consumer.signal, "signal", lambda *a: None)
    monkeypatch.setattr(consumer, "start_health_server", lambda: None)
    monkeypatch.setattr(consumer, "init_db", lambda: None)

    channel = MagicMock()
    channel.start_consuming.side_effect = KeyboardInterrupt
    connection = MagicMock()
    connection.channel.return_value = channel
    connection.is_open = True
    monkeypatch.setattr(consumer.pika, "BlockingConnection", lambda params: connection)

    consumer.start_consumer()

    channel.queue_declare.assert_called_once_with(queue="billing_queue", durable=True)
    channel.basic_qos.assert_called_once_with(prefetch_count=1)
    kwargs = channel.basic_consume.call_args.kwargs
    assert kwargs["queue"] == "billing_queue"
    assert kwargs["on_message_callback"] is consumer.process_message
    assert kwargs["auto_ack"] is False
    connection.close.assert_called_once()


def test_start_consumer_reconnects_when_rabbitmq_is_down(monkeypatch):
    monkeypatch.setattr(consumer.signal, "signal", lambda *a: None)
    monkeypatch.setattr(consumer, "start_health_server", lambda: None)
    monkeypatch.setattr(consumer, "init_db", lambda: None)
    monkeypatch.setattr(consumer, "SERVICE_READY", True)

    attempts = {"n": 0}
    channel = MagicMock()
    channel.start_consuming.side_effect = KeyboardInterrupt
    connection = MagicMock()
    connection.channel.return_value = channel

    def connect(_params):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise pika.exceptions.AMQPConnectionError("down")
        if attempts["n"] == 2:
            raise OSError("name resolution")
        return connection

    monkeypatch.setattr(consumer.pika, "BlockingConnection", connect)

    consumer.start_consumer()

    assert attempts["n"] == 3
    channel.basic_consume.assert_called_once()
