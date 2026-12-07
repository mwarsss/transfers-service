"""API tests: every endpoint, happy paths and failures, against a real database."""

import logging
from datetime import datetime

import pytest

pytestmark = pytest.mark.db


def assert_error(response, status: int, code: str) -> dict:
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert error["message"]
    return error


# ---------------------------------------------------------------- GET /health


def test_health_ok(client, conn):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# ------------------------------------------------------------- POST /transfers


def test_create_transfer_returns_201_with_fee_and_total(client, people):
    response = client.post(
        "/transfers",
        json={
            "customerId": people["alice"],
            "recipientId": people["alice_recipient"],
            "amount": "117.50",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["customerId"] == people["alice"]
    assert body["recipientId"] == people["alice_recipient"]
    assert body["amount"] == "117.50"
    assert body["fee"] == "3.53"
    assert body["total"] == "121.03"
    assert body["currency"] == "USD"
    assert body["status"] == "PENDING"
    assert datetime.fromisoformat(body["createdAt"]).tzinfo is not None
    assert response.headers["Location"] == f"/transfers/{body['id']}"


def test_created_transfer_is_saved(client, conn, make_transfer):
    created = make_transfer("50")
    row = conn.execute("SELECT * FROM transfers WHERE id = %s", (created["id"],)).fetchone()
    assert row["status"] == "PENDING"
    assert str(row["amount"]) == "50.00"
    assert str(row["fee"]) == "2.00"
    assert str(row["total"]) == "52.00"


@pytest.mark.parametrize(
    ("amount", "fee", "total"),
    [
        (10, "2.00", "12.00"),  # lower bound is allowed
        (1000, "30.00", "1030.00"),  # upper bound is allowed
        (66.67, "2.00", "68.67"),  # JSON number with cents
        ("66.84", "2.01", "68.85"),
    ],
)
def test_create_transfer_amount_boundaries_and_number_input(client, people, amount, fee, total):
    response = client.post(
        "/transfers",
        json={
            "customerId": people["alice"],
            "recipientId": people["alice_recipient"],
            "amount": amount,
        },
    )
    assert response.status_code == 201, response.text
    assert (response.json()["fee"], response.json()["total"]) == (fee, total)


@pytest.mark.parametrize(
    ("amount", "expected_text"),
    [
        ("9.99", "between 10.00 and 1000.00"),
        ("1000.01", "between 10.00 and 1000.00"),
        (-50, "between 10.00 and 1000.00"),
        (0, "between 10.00 and 1000.00"),
        ("10.001", "2 decimal places"),
        ("abc", "must be a number"),
        ("NaN", "must be a number"),
        ("1_000", "must be a number"),
        (True, "number or a numeric string"),
        (None, "number or a numeric string"),
    ],
)
def test_create_transfer_rejects_invalid_amount(client, conn, people, amount, expected_text):
    response = client.post(
        "/transfers",
        json={
            "customerId": people["alice"],
            "recipientId": people["alice_recipient"],
            "amount": amount,
        },
    )
    error = assert_error(response, 400, "VALIDATION_ERROR")
    assert expected_text in error["message"]
    assert error["details"][0]["field"] == "amount"
    assert conn.execute("SELECT count(*) AS n FROM transfers").fetchone()["n"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"recipientId": 1, "amount": "100.00"},  # missing customerId
        {"customerId": 1, "amount": "100.00"},  # missing recipientId
        {"customerId": 1, "recipientId": 1},  # missing amount
        {"customerId": "1", "recipientId": 1, "amount": "100.00"},  # id as string
        {"customerId": True, "recipientId": 1, "amount": "100.00"},  # id as boolean
        {"customerId": 1.5, "recipientId": 1, "amount": "100.00"},  # id as float
        {"customerId": 0, "recipientId": 1, "amount": "100.00"},  # id not positive
        {"customerId": 2**63, "recipientId": 1, "amount": "100.00"},  # beyond BIGINT
        {"customerId": 1, "recipientId": 1, "amount": "100.00", "status": "PAID"},  # unknown field
        {"customer_id": 1, "recipientId": 1, "amount": "100.00"},  # wrong casing
    ],
)
def test_create_transfer_rejects_bad_fields(client, people, body):
    assert_error(client.post("/transfers", json=body), 400, "VALIDATION_ERROR")


def test_create_transfer_rejects_malformed_json(client, people):
    response = client.post(
        "/transfers", content=b'{"customerId": 1,', headers={"Content-Type": "application/json"}
    )
    error = assert_error(response, 400, "VALIDATION_ERROR")
    assert "not valid JSON" in error["message"]


@pytest.mark.parametrize("payload", [None, [], "text", 42])
def test_create_transfer_rejects_non_object_body(client, people, payload):
    response = client.post("/transfers", json=payload)
    assert_error(response, 400, "VALIDATION_ERROR")


def test_create_transfer_rejects_unknown_customer(client, people):
    response = client.post(
        "/transfers",
        json={"customerId": 999, "recipientId": people["alice_recipient"], "amount": "100.00"},
    )
    error = assert_error(response, 400, "CUSTOMER_NOT_FOUND")
    assert "999" in error["message"]


def test_create_transfer_rejects_recipient_of_another_customer(client, conn, people):
    response = client.post(
        "/transfers",
        json={
            "customerId": people["alice"],
            "recipientId": people["bob_recipient"],
            "amount": "100.00",
        },
    )
    assert_error(response, 400, "RECIPIENT_NOT_FOUND")
    assert conn.execute("SELECT count(*) AS n FROM transfers").fetchone()["n"] == 0


def test_create_transfer_rejects_unknown_recipient(client, people):
    response = client.post(
        "/transfers",
        json={"customerId": people["alice"], "recipientId": 999, "amount": "100.00"},
    )
    assert_error(response, 400, "RECIPIENT_NOT_FOUND")


# ------------------------------------------------- POST /transfers idempotency


def test_retry_with_same_idempotency_key_returns_original(client, conn, make_transfer, people):
    first = make_transfer("100.00", **{"Idempotency-Key": "order-123"})

    retry = client.post(
        "/transfers",
        json={
            "customerId": people["alice"],
            "recipientId": people["alice_recipient"],
            "amount": 100,  # same value, different JSON spelling
        },
        headers={"Idempotency-Key": "order-123"},
    )

    assert retry.status_code == 200
    assert retry.headers["Idempotent-Replayed"] == "true"
    assert retry.json() == first
    assert conn.execute("SELECT count(*) AS n FROM transfers").fetchone()["n"] == 1


def test_reusing_idempotency_key_for_different_transfer_is_refused(client, make_transfer, people):
    make_transfer("100.00", **{"Idempotency-Key": "order-123"})
    response = client.post(
        "/transfers",
        json={
            "customerId": people["alice"],
            "recipientId": people["alice_recipient"],
            "amount": "200.00",
        },
        headers={"Idempotency-Key": "order-123"},
    )
    assert_error(response, 422, "IDEMPOTENCY_KEY_REUSED")


def test_idempotency_keys_are_scoped_per_customer(client, make_transfer, people):
    make_transfer("100.00", **{"Idempotency-Key": "shared-key"})
    response = client.post(
        "/transfers",
        json={
            "customerId": people["bob"],
            "recipientId": people["bob_recipient"],
            "amount": "100.00",
        },
        headers={"Idempotency-Key": "shared-key"},
    )
    assert response.status_code == 201


def test_requests_without_key_always_create_new_transfers(make_transfer):
    assert make_transfer()["id"] != make_transfer()["id"]


@pytest.mark.parametrize("key", ["", "has space", "x" * 256])
def test_invalid_idempotency_key_is_rejected(client, people, key):
    response = client.post(
        "/transfers",
        json={
            "customerId": people["alice"],
            "recipientId": people["alice_recipient"],
            "amount": "100.00",
        },
        headers={"Idempotency-Key": key},
    )
    assert_error(response, 400, "VALIDATION_ERROR")


# --------------------------------------------------------- GET /transfers/{id}


def test_get_transfer(client, make_transfer):
    created = make_transfer("250.50")
    response = client.get(f"/transfers/{created['id']}")
    assert response.status_code == 200
    assert response.json() == created
    assert response.json()["fee"] == "7.52"


def test_get_missing_transfer_returns_404(client, conn):
    assert_error(client.get("/transfers/12345"), 404, "TRANSFER_NOT_FOUND")


@pytest.mark.parametrize("bad_id", ["abc", "0", "-1", "1.5", str(2**63)])
def test_get_transfer_with_invalid_id_returns_400(client, conn, bad_id):
    assert_error(client.get(f"/transfers/{bad_id}"), 400, "VALIDATION_ERROR")


# ------------------------------------------------ PATCH /transfers/{id}/cancel


def test_cancel_pending_transfer(client, make_transfer):
    created = make_transfer()

    response = client.patch(f"/transfers/{created['id']}/cancel")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "CANCELLED"
    assert body["updatedAt"] >= body["createdAt"]
    assert client.get(f"/transfers/{created['id']}").json()["status"] == "CANCELLED"


def test_cancel_twice_returns_409(client, make_transfer):
    created = make_transfer()
    client.patch(f"/transfers/{created['id']}/cancel")

    error = assert_error(
        client.patch(f"/transfers/{created['id']}/cancel"), 409, "TRANSFER_NOT_CANCELLABLE"
    )
    assert "CANCELLED" in error["message"]


@pytest.mark.parametrize("status", ["PAID", "FAILED"])
def test_cancel_settled_transfer_returns_409(client, conn, make_transfer, status):
    created = make_transfer()
    conn.execute("UPDATE transfers SET status = %s WHERE id = %s", (status, created["id"]))

    error = assert_error(
        client.patch(f"/transfers/{created['id']}/cancel"), 409, "TRANSFER_NOT_CANCELLABLE"
    )
    assert status in error["message"]
    assert client.get(f"/transfers/{created['id']}").json()["status"] == status


def test_cancel_missing_transfer_returns_404(client, conn):
    assert_error(client.patch("/transfers/999/cancel"), 404, "TRANSFER_NOT_FOUND")


def test_cancel_requires_patch(client, make_transfer):
    created = make_transfer()
    assert_error(client.post(f"/transfers/{created['id']}/cancel"), 405, "METHOD_NOT_ALLOWED")


# ------------------------------------------------ GET /customers/{id}/transfers


def test_list_customer_transfers_newest_first(client, conn, people):
    # Insert out of time order to prove the list is sorted by created_at, not by id.
    ids = {}
    for label, hours_ago in [("one_hour", 1), ("three_hours", 3), ("two_hours", 2)]:
        ids[label] = conn.execute(
            """
            INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, created_at)
            VALUES (%s, %s, 100.00, 3.00, 103.00, now() - make_interval(hours => %s))
            RETURNING id
            """,
            (people["alice"], people["alice_recipient"], hours_ago),
        ).fetchone()["id"]

    response = client.get(f"/customers/{people['alice']}/transfers")

    assert response.status_code == 200
    body = response.json()
    assert body["customerId"] == people["alice"]
    assert body["count"] == 3
    assert [t["id"] for t in body["transfers"]] == [
        ids["one_hour"],
        ids["two_hours"],
        ids["three_hours"],
    ]


def test_list_only_shows_that_customers_transfers(client, people, make_transfer):
    make_transfer()
    response = client.get(f"/customers/{people['bob']}/transfers")
    assert response.json() == {"customerId": people["bob"], "count": 0, "transfers": []}


def test_list_filters_by_status(client, people, make_transfer):
    kept = make_transfer("10")
    cancelled = make_transfer("20")
    client.patch(f"/transfers/{cancelled['id']}/cancel")

    pending = client.get(f"/customers/{people['alice']}/transfers", params={"status": "PENDING"})
    cancelled_list = client.get(
        f"/customers/{people['alice']}/transfers", params={"status": "CANCELLED"}
    )
    paid = client.get(f"/customers/{people['alice']}/transfers", params={"status": "PAID"})

    assert [t["id"] for t in pending.json()["transfers"]] == [kept["id"]]
    assert [t["id"] for t in cancelled_list.json()["transfers"]] == [cancelled["id"]]
    assert paid.json()["transfers"] == []


@pytest.mark.parametrize("status", ["DONE", "pending", ""])
def test_list_rejects_invalid_status(client, people, status):
    response = client.get(f"/customers/{people['alice']}/transfers", params={"status": status})
    error = assert_error(response, 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == "status"


def test_list_for_missing_customer_returns_404(client, conn):
    assert_error(client.get("/customers/999/transfers"), 404, "CUSTOMER_NOT_FOUND")


# ------------------------------------------------------------------ misc


def test_unknown_route_uses_error_format(client):
    assert_error(client.get("/nope"), 404, "NOT_FOUND")


def test_openapi_docs_are_served(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths) == {
        "/health",
        "/transfers",
        "/transfers/{transfer_id}",
        "/transfers/{transfer_id}/cancel",
        "/customers/{customer_id}/transfers",
    }


def test_successful_health_checks_are_not_access_logged(client, conn, caplog):
    with caplog.at_level(logging.INFO, logger="transfers.access"):
        assert client.get("/health").status_code == 200
        assert client.get("/transfers/999").status_code == 404
    paths = [r.path for r in caplog.records if r.name == "transfers.access"]
    assert paths == ["/transfers/999"]
