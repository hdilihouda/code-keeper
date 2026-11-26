import importlib

import pytest


def test_database_url_built_from_environment():
    from app import database

    url = database.DATABASE_URL
    assert url.drivername == "postgresql+psycopg2"
    assert (url.username, url.host, url.port, url.database) == ("u", "db.test", 5432, "billing")


def test_missing_variable_raises(monkeypatch):
    from app import database

    monkeypatch.delenv("BILLING_DB_HOST")
    with pytest.raises(RuntimeError, match="BILLING_DB_HOST"):
        importlib.reload(database)
    monkeypatch.setenv("BILLING_DB_HOST", "db.test")
    importlib.reload(database)


def test_required_environment_rejects_empty(monkeypatch):
    from app import database

    monkeypatch.setenv("SOME_EMPTY", "")
    with pytest.raises(RuntimeError, match="SOME_EMPTY"):
        database.required_environment("SOME_EMPTY")
