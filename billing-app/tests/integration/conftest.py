"""Integration fixtures: real RabbitMQ + real PostgreSQL + the real billing-app
container (see docker-compose.test.yml). Orders are published to the queue and
the result is checked in the database."""
import os
import time

import pika
import pytest
import requests
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

BASE_URL = os.getenv("BILLING_BASE_URL", "http://localhost:8080").rstrip("/")
QUEUE = os.getenv("RABBITMQ_QUEUE", "billing_queue")


@pytest.fixture(scope="session")
def base_url():
    deadline = time.time() + 90
    last_error = None
    while time.time() < deadline:
        try:
            if requests.get(f"{BASE_URL}/health", timeout=2).status_code == 200:
                return BASE_URL
        except requests.RequestException as exc:
            last_error = exc
        time.sleep(1)
    pytest.fail(f"billing-app not healthy at {BASE_URL}: {last_error}")


@pytest.fixture(scope="session")
def db_engine(base_url):
    url = URL.create(
        "postgresql+psycopg2",
        username=os.getenv("BILLING_DB_USER", "billing"),
        password=os.getenv("BILLING_DB_PASSWORD", "billing"),
        host=os.getenv("BILLING_DB_HOST", "localhost"),
        port=int(os.getenv("BILLING_DB_PORT", "5432")),
        database=os.getenv("BILLING_DB_NAME", "billing_test"),
    )
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture()
def clean_orders(db_engine):
    with db_engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE orders RESTART IDENTITY"))
    yield


@pytest.fixture()
def publish():
    """Publish a raw body to the billing queue, like the api-gateway does."""

    def _publish(body):
        creds = pika.PlainCredentials(
            os.getenv("RABBITMQ_USER", "guest"), os.getenv("RABBITMQ_PASSWORD", "guest")
        )
        params = pika.ConnectionParameters(
            host=os.getenv("RABBITMQ_HOST", "localhost"),
            port=int(os.getenv("RABBITMQ_PORT", "5672")),
            credentials=creds,
        )
        conn = pika.BlockingConnection(params)
        try:
            ch = conn.channel()
            ch.queue_declare(queue=QUEUE, durable=True)
            ch.confirm_delivery()
            ch.basic_publish(
                exchange="",
                routing_key=QUEUE,
                body=body,
                properties=pika.BasicProperties(delivery_mode=2),
            )
        finally:
            conn.close()

    return _publish


@pytest.fixture()
def wait_for_orders(db_engine):
    """Poll the orders table until `count` rows exist (consumer is asynchronous)."""

    def _wait(count=1, timeout=20):
        deadline = time.time() + timeout
        rows = []
        while time.time() < deadline:
            with db_engine.connect() as conn:
                rows = conn.execute(
                    text("SELECT user_id, number_of_items, total_amount FROM orders ORDER BY id")
                ).fetchall()
            if len(rows) >= count:
                return rows
            time.sleep(0.5)
        return rows

    return _wait


@pytest.fixture()
def queue_depth():
    def _depth():
        creds = pika.PlainCredentials(
            os.getenv("RABBITMQ_USER", "guest"), os.getenv("RABBITMQ_PASSWORD", "guest")
        )
        conn = pika.BlockingConnection(
            pika.ConnectionParameters(
                host=os.getenv("RABBITMQ_HOST", "localhost"),
                port=int(os.getenv("RABBITMQ_PORT", "5672")),
                credentials=creds,
            )
        )
        try:
            return conn.channel().queue_declare(queue=QUEUE, durable=True, passive=True).method.message_count
        finally:
            conn.close()

    return _depth
