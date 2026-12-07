"""Test fixtures.

Database tests run against a real PostgreSQL server, never mocks: the
constraints, the trigger, the grants and the race-condition handling all
live in the database. They use their own database ("<DB_NAME>_test"),
created fresh for each run, so they never touch the data the API is serving.

Two accounts, as in production:
  * the owner (DB_USER / DB_PASSWORD) creates the database and sets up data;
  * the API under test logs in as a throwaway user in the least-privilege
    transfers_app group, so a missing GRANT fails the tests here instead of
    breaking only in docker compose.
"""

import os
import secrets
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.rows import dict_row

from app.config import Settings
from app.main import create_app

DB_DIR = Path(__file__).resolve().parent.parent / "db"
APP_TEST_USER = "transfers_app_test"


@pytest.fixture(scope="session")
def owner_settings() -> Settings:
    """Owner account, pointed at the test database."""
    if not os.environ.get("DB_PASSWORD"):
        pytest.skip("DB_* environment variables not set; skipping database tests")
    base = Settings.from_env()
    return replace(base, db_name=f"{base.db_name}_test")


@pytest.fixture(scope="session")
def database(owner_settings: Settings) -> Settings:
    """Create an empty test database with schema.sql loaded, plus a
    least-privilege login. Returns the settings the API should use."""
    server = replace(owner_settings, db_name=owner_settings.db_name.removesuffix("_test"))
    with psycopg.connect(server.conninfo(), autocommit=True) as conn:
        name = sql.Identifier(owner_settings.db_name)
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))

    password = secrets.token_urlsafe(24)
    with psycopg.connect(owner_settings.conninfo(), autocommit=True) as conn:
        conn.execute((DB_DIR / "schema.sql").read_text())
        user = sql.Identifier(APP_TEST_USER)
        conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(user))
        conn.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} IN ROLE transfers_app").format(
                user, sql.Literal(password)
            )
        )
    return replace(owner_settings, db_user=APP_TEST_USER, db_password=password, pool_max_size=20)


@pytest.fixture
def conn(database: Settings, owner_settings: Settings):
    """An owner connection for test setup, with every table emptied first."""
    with psycopg.connect(owner_settings.conninfo(), autocommit=True, row_factory=dict_row) as c:
        c.execute("TRUNCATE transfers, recipients, customers RESTART IDENTITY CASCADE")
        yield c


@pytest.fixture
def app_conn(database: Settings, conn):
    """A connection as the API's least-privilege user (tables already emptied)."""
    with psycopg.connect(database.conninfo(), autocommit=True, row_factory=dict_row) as c:
        yield c


@pytest.fixture(scope="session")
def client(database: Settings):
    with TestClient(create_app(database)) as test_client:
        yield test_client


@pytest.fixture
def people(conn) -> dict[str, int]:
    """Two customers, each with one recipient, plus a customer with no recipients."""
    ids = {}
    for key, name, email in [
        ("alice", "Alice Test", "alice@example.com"),
        ("bob", "Bob Test", "bob@example.com"),
        ("carol", "Carol Test", "carol@example.com"),
    ]:
        ids[key] = conn.execute(
            "INSERT INTO customers (full_name, email) VALUES (%s, %s) RETURNING id", (name, email)
        ).fetchone()["id"]
    for key, owner, name in [
        ("alice_recipient", "alice", "Ann Recipient"),
        ("bob_recipient", "bob", "Ben Recipient"),
    ]:
        ids[key] = conn.execute(
            "INSERT INTO recipients (customer_id, full_name) VALUES (%s, %s) RETURNING id",
            (ids[owner], name),
        ).fetchone()["id"]
    return ids


@pytest.fixture
def make_transfer(client, people):
    """POST a valid transfer for Alice and return the JSON response."""

    def _make(amount="100.00", **headers) -> dict:
        response = client.post(
            "/transfers",
            json={
                "customerId": people["alice"],
                "recipientId": people["alice_recipient"],
                "amount": amount,
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text
        return response.json()

    return _make
