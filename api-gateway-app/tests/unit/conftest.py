"""Unit-test fixtures: no RabbitMQ, no inventory service, no Cognito.

app.auth / app.routes read their configuration at import time, so the
environment is set here, before the app is imported.
"""
import os
import time

for key, value in {
    "COGNITO_USER_POOL_ID": "eu-west-1_TESTPOOL",
    "COGNITO_CLIENT_ID": "test-client",
    "INVENTORY_SERVICE_URL": "http://inventory.test:8080",
    "RABBITMQ_HOST": "rabbit.test",
    "RABBITMQ_PORT": "5672",
    "RABBITMQ_USER": "guest",
    "RABBITMQ_PASSWORD": "guest",
    "RABBITMQ_QUEUE": "billing_queue",
}.items():
    os.environ.setdefault(key, value)

import jwt  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from app import create_app  # noqa: E402
from app import auth  # noqa: E402

ISSUER = auth._issuer


@pytest.fixture(scope="session")
def private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture()
def make_token(private_key):
    def _make(**overrides):
        claims = {
            "iss": ISSUER,
            "exp": int(time.time()) + 300,
            "token_use": "access",
            "client_id": "test-client",
            "sub": "user-1",
        }
        claims.update(overrides)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "k1"})

    return _make


@pytest.fixture()
def app(monkeypatch, private_key):
    class FakeJwks:
        def get_signing_key_from_jwt(self, _token):
            class Key:
                key = private_key.public_key()

            return Key()

    monkeypatch.setattr(auth, "_jwks_client", FakeJwks())
    return create_app()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def auth_headers(make_token):
    return {"Authorization": f"Bearer {make_token()}"}
