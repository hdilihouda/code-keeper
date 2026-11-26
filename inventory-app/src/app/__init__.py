import os

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text
from sqlalchemy.engine import URL
from dotenv import load_dotenv

load_dotenv()

db = SQLAlchemy()


def required_environment(*names):
    missing = [name for name in names if not os.getenv(name)]
    if missing:
        raise RuntimeError(f"Missing required Inventory configuration: {', '.join(missing)}")


# Any fixed number works: every process of the app uses the same one.
TABLES_LOCK_ID = 7240001


def create_tables():
    """Create the missing tables, one process at a time.

    gunicorn starts several workers, and ECS several tasks, at the same moment.
    Two concurrent CREATE TABLE for the same table fail in PostgreSQL
    (duplicate key in pg_type), so the creation runs under a transaction-level
    advisory lock: the other processes wait, then find the tables there.
    """
    with db.engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": TABLES_LOCK_ID})
        db.metadata.create_all(bind=connection)


def create_app():
    app = Flask(__name__)

    required_environment(
        "INVENTORY_DB_USER",
        "INVENTORY_DB_PASSWORD",
        "INVENTORY_DB_HOST",
        "INVENTORY_DB_PORT",
        "INVENTORY_DB_NAME",
    )

    app.config["SQLALCHEMY_DATABASE_URI"] = URL.create(
        drivername="postgresql+psycopg2",
        username=os.environ["INVENTORY_DB_USER"],
        password=os.environ["INVENTORY_DB_PASSWORD"],
        host=os.environ["INVENTORY_DB_HOST"],
        port=int(os.environ["INVENTORY_DB_PORT"]),
        database=os.environ["INVENTORY_DB_NAME"],
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)

    with app.app_context():
        from . import models  # noqa: F401

        create_tables()

    from .routes import inventory_bp

    app.register_blueprint(inventory_bp)
    return app
