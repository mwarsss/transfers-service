"""Test fixtures.

Database tests run against a real PostgreSQL server, never mocks: the
constraints, the trigger and the race-condition handling all live in the
database. They use their own database ("<DB_NAME>_test"), created fresh for
each run, so they never touch the data the API is serving.
"""

import os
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


@pytest.fixture(scope="session")
def settings() -> Settings:
    if not os.environ.get("DB_PASSWORD"):
        pytest.skip("DB_* environment variables not set; skipping database tests")
    base = Settings.from_env()
    return replace(base, db_name=f"{base.db_name}_test", pool_max_size=20)


@pytest.fixture(scope="session")
def database(settings: Settings) -> Settings:
    """Create an empty test database and load schema.sql into it."""
    admin = replace(settings, db_name=settings.db_name.removesuffix("_test"))
    with psycopg.connect(admin.conninfo(), autocommit=True) as conn:
        name = sql.Identifier(settings.db_name)
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))
    with psycopg.connect(settings.conninfo(), autocommit=True) as conn:
        conn.execute((DB_DIR / "schema.sql").read_text())
    return settings


@pytest.fixture
def conn(database: Settings):
    """A direct connection, with every table emptied before the test."""
    with psycopg.connect(database.conninfo(), autocommit=True, row_factory=dict_row) as c:
        c.execute("TRUNCATE transfers, recipients, customers RESTART IDENTITY CASCADE")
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
