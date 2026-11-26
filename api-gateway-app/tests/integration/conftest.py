"""Integration fixtures: real RabbitMQ + the real api-gateway-app container
(see docker-compose.test.yml).

The test process also runs a small Flask server (port STUB_PORT) that plays
the fake Cognito JWKS endpoint and the fake inventory-app, so the gateway
validates real RS256 tokens and really proxies over HTTP.
"""
import base64
import json
import os
import threading
import time

import jwt
import pika
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa
from flask import Flask, jsonify, request
from werkzeug.serving import make_server

BASE_URL = os.getenv("GATEWAY_BASE_URL", "http://localhost:3000").rstrip("/")
STUB_PORT = int(os.getenv("STUB_PORT", "9000"))
POOL_ID = os.getenv("COGNITO_USER_POOL_ID", "eu-west-1_TESTPOOL")
CLIENT_ID = os.getenv("COGNITO_CLIENT_ID", "test-client")
QUEUE = os.getenv("RABBITMQ_QUEUE", "billing_queue")
ISSUER = f"https://cognito-idp.{POOL_ID.split('_')[0]}.amazonaws.com/{POOL_ID}"


def _b64(n):
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.fixture(scope="session")
def private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def inventory_calls():
    """Requests received by the fake inventory-app."""
    return []


@pytest.fixture(scope="session", autouse=True)
def stub_server(private_key, inventory_calls):
    numbers = private_key.public_key().public_numbers()
    jwks = {"keys": [{"kty": "RSA", "kid": "k1", "use": "sig", "alg": "RS256", "n": _b64(numbers.n), "e": _b64(numbers.e)}]}

    stub = Flask("stub")

    @stub.get("/jwks.json")
    def jwks_endpoint():
        return jsonify(jwks)

    @stub.route("/api/movies", defaults={"path": ""}, methods=["GET", "POST", "DELETE"])
    @stub.route("/api/movies/<path:path>", methods=["GET", "PUT", "DELETE"])
    def inventory(path):
        inventory_calls.append(
            {"method": request.method, "path": request.path, "query": request.args.to_dict(), "body": request.get_data(as_text=True)}
        )
        if path == "999999":  # a movie id that does not exist
            return jsonify({"error": "Movie not found"}), 404
        return jsonify({"from": "fake-inventory", "path": request.path}), 200

    server = make_server("0.0.0.0", STUB_PORT, stub, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()


@pytest.fixture(scope="session")
def base_url(stub_server):
    deadline = time.time() + 90
    last_error = None
    while time.time() < deadline:
        try:
            if requests.get(f"{BASE_URL}/health", timeout=2).status_code == 200:
                return BASE_URL
        except requests.RequestException as exc:
            last_error = exc
        time.sleep(1)
    pytest.fail(f"api-gateway-app not healthy at {BASE_URL}: {last_error}")


@pytest.fixture()
def make_token(private_key):
    def _make(**overrides):
        claims = {"iss": ISSUER, "exp": int(time.time()) + 300, "token_use": "access", "client_id": CLIENT_ID, "sub": "u1"}
        claims.update(overrides)
        return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "k1"})

    return _make


@pytest.fixture()
def auth(make_token):
    return {"Authorization": f"Bearer {make_token()}"}


def _rabbit_connection():
    return pika.BlockingConnection(
        pika.ConnectionParameters(
            host=os.getenv("RABBITMQ_HOST", "localhost"),
            port=int(os.getenv("RABBITMQ_PORT", "5672")),
            credentials=pika.PlainCredentials(os.getenv("RABBITMQ_USER", "guest"), os.getenv("RABBITMQ_PASSWORD", "guest")),
        )
    )


@pytest.fixture()
def empty_queue():
    conn = _rabbit_connection()
    try:
        ch = conn.channel()
        ch.queue_declare(queue=QUEUE, durable=True)
        ch.queue_purge(QUEUE)
    finally:
        conn.close()


@pytest.fixture()
def read_queue():
    """Return and ack every message currently in the billing queue."""

    def _read():
        conn = _rabbit_connection()
        try:
            ch = conn.channel()
            ch.queue_declare(queue=QUEUE, durable=True)
            messages = []
            while True:
                method, props, body = ch.basic_get(QUEUE, auto_ack=True)
                if method is None:
                    return messages
                messages.append((props, json.loads(body)))
        finally:
            conn.close()

    return _read
