"""Unit-test fixtures: no Postgres, no RabbitMQ.

app.consumer / app.database read their configuration at import time, so the
environment is set here, before anything imports them. The SQLAlchemy engine
is lazy: nothing connects to the (fake) database host.
"""
import os

for key, value in {
    "RABBITMQ_HOST": "rabbit.test",
    "RABBITMQ_PORT": "5672",
    "RABBITMQ_USER": "guest",
    "RABBITMQ_PASSWORD": "guest",
    "RABBITMQ_QUEUE": "billing_queue",
    "BILLING_DB_USER": "u",
    "BILLING_DB_PASSWORD": "p",
    "BILLING_DB_HOST": "db.test",
    "BILLING_DB_PORT": "5432",
    "BILLING_DB_NAME": "billing",
}.items():
    os.environ.setdefault(key, value)

from unittest.mock import MagicMock  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture()
def session(monkeypatch):
    """Replace SessionLocal with a mock session so process_message never touches a DB."""
    fake = MagicMock(name="session")
    monkeypatch.setattr("app.consumer.SessionLocal", lambda: fake)
    return fake


@pytest.fixture()
def channel():
    ch = MagicMock(name="channel")
    return ch


@pytest.fixture()
def method():
    m = MagicMock(name="method")
    m.delivery_tag = 42
    return m
