import pytest

import app as app_pkg

DB_VARS = {
    "INVENTORY_DB_USER": "inv_user",
    "INVENTORY_DB_PASSWORD": "s3cr3t",
    "INVENTORY_DB_HOST": "db.example",
    "INVENTORY_DB_PORT": "5433",
    "INVENTORY_DB_NAME": "inventory",
}


@pytest.fixture()
def full_env(monkeypatch):
    for key, value in DB_VARS.items():
        monkeypatch.setenv(key, value)
    # Never touch a real database in unit tests.
    monkeypatch.setattr(app_pkg, "create_tables", lambda: None)


def test_required_environment_passes_when_all_set(monkeypatch):
    monkeypatch.setenv("FOO", "1")
    monkeypatch.setenv("BAR", "2")

    app_pkg.required_environment("FOO", "BAR")  # must not raise


def test_required_environment_lists_every_missing_variable(monkeypatch):
    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.delenv("BAR", raising=False)
    monkeypatch.setenv("BAZ", "ok")

    with pytest.raises(RuntimeError) as exc:
        app_pkg.required_environment("FOO", "BAR", "BAZ")

    assert "FOO" in str(exc.value)
    assert "BAR" in str(exc.value)
    assert "BAZ" not in str(exc.value)


def test_required_environment_treats_empty_value_as_missing(monkeypatch):
    monkeypatch.setenv("FOO", "")

    with pytest.raises(RuntimeError):
        app_pkg.required_environment("FOO")


def test_create_app_fails_without_configuration(monkeypatch):
    for key in DB_VARS:
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(RuntimeError, match="INVENTORY_DB_USER"):
        app_pkg.create_app()


def test_create_app_builds_postgres_uri(full_env):
    flask_app = app_pkg.create_app()
    uri = flask_app.config["SQLALCHEMY_DATABASE_URI"]

    assert uri.drivername == "postgresql+psycopg2"
    assert uri.username == "inv_user"
    assert uri.password == "s3cr3t"
    assert uri.host == "db.example"
    assert uri.port == 5433
    assert uri.database == "inventory"
    assert flask_app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] is False


def test_create_app_registers_blueprint(full_env):
    flask_app = app_pkg.create_app()

    assert "inventory" in flask_app.blueprints
    assert "inventory.health" in flask_app.view_functions


def test_create_app_creates_tables(monkeypatch):
    for key, value in DB_VARS.items():
        monkeypatch.setenv(key, value)
    calls = []
    monkeypatch.setattr(app_pkg, "create_tables", lambda: calls.append(1))

    app_pkg.create_app()

    assert calls == [1]


def test_create_tables_creates_the_tables(flask_app):
    # SQLite here: no advisory lock (PostgreSQL only), the tables are created.
    with flask_app.app_context():
        app_pkg.db.drop_all()
        app_pkg.create_tables()
        tables = app_pkg.db.inspect(app_pkg.db.engine).get_table_names()

    assert tables, "create_tables created no table"


def test_create_tables_is_idempotent(flask_app):
    with flask_app.app_context():
        app_pkg.create_tables()
        app_pkg.create_tables()  # tables already there: must not raise


def test_create_app_rejects_non_numeric_port(full_env, monkeypatch):
    monkeypatch.setenv("INVENTORY_DB_PORT", "abc")

    with pytest.raises(ValueError):
        app_pkg.create_app()