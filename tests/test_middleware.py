"""Security headers, request ids, body limit, the 500 fallback and JSON logs.

These run without a database: the app points at a port nothing listens on,
and none of these behaviours needs a query.
"""

import json
import logging
import re
import socket

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.context import request_id_var
from app.log import JsonFormatter
from app.main import create_app
from app.middleware import API_CSP, SECURITY_HEADERS


def offline_settings(**overrides) -> Settings:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return Settings("127.0.0.1", port, "none", "none", "none", db_timeout_seconds=1, **overrides)


@pytest.fixture(scope="module")
def app():
    application = create_app(offline_settings(max_body_bytes=1024))

    @application.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret internal detail")

    return application


@pytest.fixture(scope="module")
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def invalid_transfer(client, **kwargs):
    return client.post(
        "/transfers", json={"customerId": 1, "recipientId": 1, "amount": "5"}, **kwargs
    )


# ------------------------------------------------------------ security headers


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.get("/health"),  # 503 here: no database
        lambda c: invalid_transfer(c),  # 400
        lambda c: c.get("/nope"),  # 404
        lambda c: c.get("/boom"),  # 500
    ],
)
def test_security_headers_on_every_response(client, call):
    response = call(client)
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value
    assert response.headers["Content-Security-Policy"] == API_CSP


def test_docs_still_render_without_the_strict_csp(client):
    response = client.get("/docs")
    assert response.status_code == 200
    assert "swagger-ui" in response.text
    assert "Content-Security-Policy" not in response.headers
    assert response.headers["X-Content-Type-Options"] == "nosniff"


# ------------------------------------------------------------------ request id


def test_request_id_is_generated(client):
    response = invalid_transfer(client)
    request_id = response.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)
    assert response.json()["error"]["requestId"] == request_id


def test_safe_request_id_is_echoed(client):
    response = invalid_transfer(client, headers={"X-Request-ID": "trace-abc.123_x"})
    assert response.headers["X-Request-ID"] == "trace-abc.123_x"
    assert response.json()["error"]["requestId"] == "trace-abc.123_x"


@pytest.mark.parametrize("unsafe", ["a" * 65, "<script>", "id with spaces", "x\tfake=1", ""])
def test_unsafe_request_id_is_replaced(client, unsafe):
    response = invalid_transfer(client, headers={"X-Request-ID": unsafe})
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


def test_each_request_gets_its_own_id(client):
    ids = {invalid_transfer(client).headers["X-Request-ID"] for _ in range(5)}
    assert len(ids) == 5


# ------------------------------------------------------------------ body limit


def test_oversized_body_is_rejected_with_413(client):
    response = client.post(
        "/transfers",
        content=b'{"pad": "' + b"x" * 2000 + b'"}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_oversized_chunked_body_without_content_length_is_rejected(client):
    def chunks():
        yield b'{"pad": "'
        for _ in range(20):
            yield b"x" * 100
        yield b'"}'

    response = client.post(
        "/transfers", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_normal_body_is_not_affected(client):
    assert invalid_transfer(client).status_code == 400  # reaches validation


# ---------------------------------------------------------------- 500 fallback


def test_unhandled_error_returns_generic_500_without_internals(client, caplog):
    with caplog.at_level(logging.ERROR, logger="transfers"):
        response = client.get("/boom")

    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "INTERNAL_ERROR"
    assert "secret internal detail" not in response.text
    assert error["requestId"] == response.headers["X-Request-ID"]
    # ...but the details are in our logs.
    assert any("secret internal detail" in r.getMessage() or r.exc_info for r in caplog.records)


# ---------------------------------------------------------------------- logging


def test_access_log_line_per_request(client, caplog):
    with caplog.at_level(logging.INFO, logger="transfers.access"):
        response = invalid_transfer(client)

    record = next(r for r in caplog.records if r.name == "transfers.access")
    assert (record.method, record.path, record.status) == ("POST", "/transfers", 400)
    assert record.duration_ms >= 0
    assert response.status_code == 400


def test_json_formatter_includes_request_id_and_fields():
    record = logging.LogRecord(
        "transfers.access", logging.INFO, __file__, 1, "GET /x 200", (), None
    )
    record.status = 200
    record.duration_ms = 1.5
    token = request_id_var.set("req-1")
    try:
        entry = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)

    assert entry["request_id"] == "req-1"
    assert entry["message"] == "GET /x 200"
    assert entry["status"] == 200
    assert entry["duration_ms"] == 1.5
    assert entry["level"] == "INFO"


def test_failed_health_checks_are_logged(client, caplog):
    with caplog.at_level(logging.INFO, logger="transfers.access"):
        response = client.get("/health")  # 503: no database in these tests
    assert response.status_code == 503
    assert any(r.name == "transfers.access" and r.status == 503 for r in caplog.records)
