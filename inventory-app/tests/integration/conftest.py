"""Integration fixtures: talk over HTTP to the real inventory-app container,
which is itself connected to a real PostgreSQL (see docker-compose.test.yml)."""
import os
import time

import pytest
import requests
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

BASE_URL = os.getenv("INVENTORY_BASE_URL", "http://localhost:8080").rstrip("/")


@pytest.fixture(scope="session")
def base_url():
    deadline = time.time() + 60
    last_error = None
    while time.time() < deadline:
        try:
            if requests.get(f"{BASE_URL}/health", timeout=2).status_code == 200:
                return BASE_URL
        except requests.RequestException as exc:
            last_error = exc
        time.sleep(1)
    pytest.fail(f"inventory-app not healthy at {BASE_URL}: {last_error}")


@pytest.fixture(scope="session")
def db_engine():
    url = URL.create(
        "postgresql+psycopg2",
        username=os.getenv("INVENTORY_DB_USER", "inventory"),
        password=os.getenv("INVENTORY_DB_PASSWORD", "inventory"),
        host=os.getenv("INVENTORY_DB_HOST", "localhost"),
        port=int(os.getenv("INVENTORY_DB_PORT", "5432")),
        database=os.getenv("INVENTORY_DB_NAME", "inventory_test"),
    )
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture()
def api(base_url):
    """Small HTTP helper; wipes the table before every test."""

    class Api:
        def request(self, method, path, **kwargs):
            return requests.request(method, f"{base_url}{path}", timeout=5, **kwargs)

        def get(self, path, **kw):
            return self.request("GET", path, **kw)

        def post(self, path, **kw):
            return self.request("POST", path, **kw)

        def put(self, path, **kw):
            return self.request("PUT", path, **kw)

        def delete(self, path, **kw):
            return self.request("DELETE", path, **kw)

    client = Api()
    client.delete("/api/movies")
    yield client
    client.delete("/api/movies")