import os
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.engine import URL
from sqlalchemy.orm import declarative_base, sessionmaker
from dotenv import load_dotenv

load_dotenv()

def required_environment(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required Billing database configuration: {name}")
    return value


DB_USER = required_environment("BILLING_DB_USER")
DB_PASSWORD = required_environment("BILLING_DB_PASSWORD")
DB_HOST = required_environment("BILLING_DB_HOST")
DB_PORT = required_environment("BILLING_DB_PORT")
DB_NAME = required_environment("BILLING_DB_NAME")

DATABASE_URL = URL.create(
    drivername="postgresql+psycopg2",
    username=DB_USER,
    password=DB_PASSWORD,
    host=DB_HOST,
    port=int(DB_PORT),
    database=DB_NAME,
)

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def ensure_database():
    """Create the billing database on the server if it does not exist yet.

    Each environment has one PostgreSQL server for inventory-app and
    billing-app. RDS only creates the server's first database (inventory's),
    so billing-app creates its own, connected to the `postgres` maintenance
    database. Several billing tasks may start together: the one that loses the
    race gets "already exists" (42P04), which is fine.
    """
    admin = create_engine(DATABASE_URL.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": DB_NAME}
            ).scalar()
            if exists:
                return False
            quoted = connection.dialect.identifier_preparer.quote(DB_NAME)
            try:
                connection.execute(text(f"CREATE DATABASE {quoted}"))
            except ProgrammingError as error:
                if getattr(error.orig, "pgcode", None) != "42P04":  # duplicate_database
                    raise
                return False
            return True
    finally:
        admin.dispose()
