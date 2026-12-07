"""The database rejects bad data on its own, even if the API were bypassed."""

import pytest
from psycopg import errors

pytestmark = pytest.mark.db

INSERT = """
    INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, status)
    VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
"""


def insert(conn, people, amount="100.00", fee="3.00", total="103.00", status="PENDING", **kw):
    customer = kw.get("customer", people["alice"])
    recipient = kw.get("recipient", people["alice_recipient"])
    return conn.execute(INSERT, (customer, recipient, amount, fee, total, status)).fetchone()["id"]


def test_valid_row_is_accepted(conn, people):
    assert insert(conn, people) > 0


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"status": "SENT"}, "transfers_status_check"),
        ({"amount": "9.99", "fee": "2.00", "total": "11.99"}, "transfers_amount_range_check"),
        (
            {"amount": "1000.01", "fee": "30.00", "total": "1030.01"},
            "transfers_amount_range_check",
        ),
        ({"fee": "1.99", "total": "101.99"}, "transfers_fee_minimum_check"),
        ({"total": "104.00"}, "transfers_total_check"),
    ],
)
def test_check_constraints(conn, people, overrides, constraint):
    with pytest.raises(errors.CheckViolation) as exc:
        insert(conn, people, **overrides)
    assert exc.value.diag.constraint_name == constraint


def test_recipient_must_belong_to_the_customer(conn, people):
    with pytest.raises(errors.ForeignKeyViolation) as exc:
        insert(conn, people, recipient=people["bob_recipient"])
    assert exc.value.diag.constraint_name == "transfers_recipient_owner_fkey"


def test_money_is_stored_to_the_cent(conn, people):
    transfer_id = insert(conn, people, amount="100.004", fee="3.00", total="103.004")
    row = conn.execute("SELECT amount, total FROM transfers WHERE id = %s", (transfer_id,))
    assert [str(v) for v in row.fetchone().values()] == ["100.00", "103.00"]


def test_duplicate_idempotency_key_for_same_customer_is_rejected(conn, people):
    sql = """
        INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, idempotency_key)
        VALUES (%s, %s, 100.00, 3.00, 103.00, 'k1')
    """
    conn.execute(sql, (people["alice"], people["alice_recipient"]))
    with pytest.raises(errors.UniqueViolation):
        conn.execute(sql, (people["alice"], people["alice_recipient"]))


def test_customer_email_is_unique_ignoring_case(conn, people):
    with pytest.raises(errors.UniqueViolation):
        conn.execute("INSERT INTO customers (full_name, email) VALUES ('Dup', 'ALICE@example.com')")


def test_customer_with_transfers_cannot_be_deleted(conn, people):
    insert(conn, people)
    with pytest.raises(errors.ForeignKeyViolation):
        conn.execute("DELETE FROM customers WHERE id = %s", (people["alice"],))


@pytest.mark.parametrize("final_status", ["PAID", "FAILED", "CANCELLED"])
def test_final_statuses_cannot_change(conn, people, final_status):
    transfer_id = insert(conn, people)
    conn.execute("UPDATE transfers SET status = %s WHERE id = %s", (final_status, transfer_id))
    with pytest.raises(errors.IntegrityConstraintViolation, match="cannot change status"):
        conn.execute("UPDATE transfers SET status = 'PENDING' WHERE id = %s", (transfer_id,))


@pytest.mark.parametrize(
    "assignment",
    ["amount = 200.00, total = 203.00", "fee = 4.00, total = 104.00", "created_at = now()"],
)
def test_money_and_history_are_immutable(conn, people, assignment):
    transfer_id = insert(conn, people)
    with pytest.raises(errors.IntegrityConstraintViolation, match="immutable"):
        conn.execute(f"UPDATE transfers SET {assignment} WHERE id = %s", (transfer_id,))  # noqa: S608
