import jwt
import pytest

from app import auth


def test_missing_authorization_header(client):
    r = client.get("/api/movies")
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"
    assert r.get_json() == {"error": "Missing bearer token"}


@pytest.mark.parametrize("header", ["Basic abc", "Bearer", "Bearer ", "token"])
def test_wrong_scheme_or_empty_token(client, header):
    r = client.get("/api/movies", headers={"Authorization": header})
    assert r.status_code == 401


def test_garbage_token_is_rejected(client):
    r = client.get("/api/movies", headers={"Authorization": "Bearer not.a.jwt"})
    assert r.status_code == 401
    assert r.get_json() == {"error": "Invalid or expired token"}


def test_expired_token_is_rejected(client, make_token):
    r = client.get("/api/movies", headers={"Authorization": f"Bearer {make_token(exp=1)}"})
    assert r.status_code == 401


def test_wrong_issuer_is_rejected(client, make_token):
    token = make_token(iss="https://evil.example.com/pool")
    r = client.get("/api/movies", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_id_token_is_rejected(client, make_token):
    token = make_token(token_use="id")
    r = client.get("/api/movies", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_token_of_another_app_client_is_rejected(client, make_token):
    token = make_token(client_id="someone-else")
    r = client.get("/api/movies", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


@pytest.mark.parametrize("missing", ["exp", "iss", "token_use", "client_id"])
def test_token_without_required_claim_is_rejected(client, make_token, missing):
    token = make_token(**{missing: None})
    r = client.get("/api/movies", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_token_signed_with_another_key_is_rejected(client):
    from cryptography.hazmat.primitives.asymmetric import rsa

    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = jwt.encode(
        {"iss": auth._issuer, "exp": 9999999999, "token_use": "access", "client_id": "test-client"},
        other,
        algorithm="RS256",
    )
    r = client.get("/api/movies", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_jwks_unreachable_returns_503(app, monkeypatch, make_token):
    class Broken:
        def get_signing_key_from_jwt(self, _t):
            raise jwt.PyJWKClientConnectionError("cognito down")

    monkeypatch.setattr(auth, "_jwks_client", Broken())
    r = app.test_client().get("/api/movies", headers={"Authorization": f"Bearer {make_token()}"})
    assert r.status_code == 503


def test_required_environment_rejects_missing(monkeypatch):
    monkeypatch.delenv("NOPE_VAR", raising=False)
    with pytest.raises(RuntimeError, match="NOPE_VAR"):
        auth.required_environment("NOPE_VAR")


def test_jwks_url_override(monkeypatch):
    import importlib

    monkeypatch.setenv("COGNITO_JWKS_URL", "http://stub/jwks.json")
    importlib.reload(auth)
    assert auth._jwks_url == "http://stub/jwks.json"
    monkeypatch.delenv("COGNITO_JWKS_URL")
    importlib.reload(auth)
    assert auth._jwks_url.endswith("/.well-known/jwks.json")
