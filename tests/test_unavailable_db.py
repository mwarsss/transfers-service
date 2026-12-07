"""Behaviour when PostgreSQL cannot be reached. Needs no database at all."""

import socket

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def unused_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def offline_client():
    settings = Settings(
        db_host="127.0.0.1",
        db_port=unused_port(),  # nothing listens here
        db_name="none",
        db_user="none",
        db_password="none",
        db_timeout_seconds=1,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def test_health_returns_503_when_database_is_down(offline_client):
    response = offline_client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unreachable"}


def test_endpoints_return_503_not_500_when_database_is_down(offline_client):
    response = offline_client.get("/transfers/1")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


def test_validation_still_works_without_database(offline_client):
    # Input is checked before any connection is needed.
    response = offline_client.post(
        "/transfers", json={"customerId": 1, "recipientId": 1, "amount": "5.00"}
    )
    assert response.status_code == 400


def test_missing_settings_fail_fast():
    with pytest.raises(RuntimeError, match="DB_PASSWORD"):
        Settings.from_env({"DB_HOST": "h", "DB_NAME": "n", "DB_USER": "u"})


def test_password_is_not_in_repr():
    settings = Settings("h", 5432, "n", "u", "s3cret-value")
    assert "s3cret-value" not in repr(settings)


def test_connections_carry_server_side_timeouts():
    conninfo = Settings("h", 5432, "n", "u", "p", statement_timeout_ms=1234).conninfo()
    assert "statement_timeout=1234" in conninfo
    assert "idle_in_transaction_session_timeout=2468" in conninfo
