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


# ---- ensure_database ------------------------------------------------------

class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class _FakeConnection:
    def __init__(self, exists, create_error=None):
        from sqlalchemy.dialects import postgresql

        self.exists = exists
        self.create_error = create_error
        self.statements = []
        self.dialect = postgresql.dialect()

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        if sql.startswith("SELECT"):
            return _FakeResult(1 if self.exists else None)
        if self.create_error:
            raise self.create_error
        return _FakeResult(None)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeEngine:
    def __init__(self, connection):
        self.connection = connection
        self.url = None

    def connect(self):
        return self.connection

    def dispose(self):
        pass


def _fake_engine(monkeypatch, database, connection):
    engine = _FakeEngine(connection)

    def create_engine(url, **kwargs):
        engine.url = url
        assert kwargs.get("isolation_level") == "AUTOCOMMIT"  # CREATE DATABASE cannot run in a transaction
        return engine

    monkeypatch.setattr(database, "create_engine", create_engine)
    return engine


def test_ensure_database_creates_a_missing_database(monkeypatch):
    from app import database

    connection = _FakeConnection(exists=False)
    engine = _fake_engine(monkeypatch, database, connection)

    assert database.ensure_database() is True
    assert engine.url.database == "postgres"
    assert connection.statements[-1] == "CREATE DATABASE billing"


def test_ensure_database_leaves_an_existing_database(monkeypatch):
    from app import database

    connection = _FakeConnection(exists=True)
    _fake_engine(monkeypatch, database, connection)

    assert database.ensure_database() is False
    assert not any(s.startswith("CREATE") for s in connection.statements)


def test_ensure_database_ignores_a_concurrent_creation(monkeypatch):
    from sqlalchemy.exc import ProgrammingError

    from app import database

    class DuplicateDatabase(Exception):
        pgcode = "42P04"

    connection = _FakeConnection(exists=False, create_error=ProgrammingError("CREATE", {}, DuplicateDatabase()))
    _fake_engine(monkeypatch, database, connection)

    assert database.ensure_database() is False
