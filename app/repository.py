"""All SQL lives here. Every value is passed as a parameter (%s), never formatted
into the SQL text, so user input cannot inject SQL."""

from decimal import Decimal

from psycopg import Connection
from psycopg.rows import DictRow

Conn = Connection[DictRow]

COLUMNS = (
    "id, customer_id, recipient_id, amount, fee, total, status, "
    "idempotency_key, created_at, updated_at"
)


def ping(conn: Conn) -> None:
    conn.execute("SELECT 1")


def customer_exists(conn: Conn, customer_id: int) -> bool:
    row = conn.execute("SELECT 1 FROM customers WHERE id = %s", (customer_id,)).fetchone()
    return row is not None


def insert_transfer(
    conn: Conn,
    *,
    customer_id: int,
    recipient_id: int,
    amount: Decimal,
    fee: Decimal,
    total: Decimal,
    idempotency_key: str | None,
) -> DictRow | None:
    """Insert a PENDING transfer in one statement (one round trip, atomic).

    INSERT ... SELECT FROM recipients inserts a row only if the recipient
    exists *and* belongs to the customer. Returns None, inserting nothing, if:
      * the recipient is not the customer's (or either does not exist), or
      * this customer already used the idempotency key. A concurrent insert
        with the same key waits for the first to commit, then lands here
        too, so it can never create a duplicate.
    The caller works out which case it was, off the hot path.
    """
    return conn.execute(
        f"""
        INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, idempotency_key)
        SELECT r.customer_id, r.id, %(amount)s, %(fee)s, %(total)s, %(key)s
        FROM recipients r
        WHERE r.id = %(recipient_id)s AND r.customer_id = %(customer_id)s
        ON CONFLICT (customer_id, idempotency_key) DO NOTHING
        RETURNING {COLUMNS}
        """,  # noqa: S608 - COLUMNS is a constant, not user input
        {
            "customer_id": customer_id,
            "recipient_id": recipient_id,
            "amount": amount,
            "fee": fee,
            "total": total,
            "key": idempotency_key,
        },
    ).fetchone()


def get_transfer_by_idempotency_key(conn: Conn, customer_id: int, key: str) -> DictRow | None:
    return conn.execute(
        f"SELECT {COLUMNS} FROM transfers WHERE customer_id = %s AND idempotency_key = %s",  # noqa: S608
        (customer_id, key),
    ).fetchone()


def get_transfer(conn: Conn, transfer_id: int) -> DictRow | None:
    return conn.execute(
        f"SELECT {COLUMNS} FROM transfers WHERE id = %s",  # noqa: S608
        (transfer_id,),
    ).fetchone()


def cancel_if_pending(conn: Conn, transfer_id: int) -> DictRow | None:
    """Check and change in one statement, so two simultaneous cancels (or a
    cancel racing a payment) cannot both succeed. Returns None if the transfer
    does not exist or is not PENDING."""
    return conn.execute(
        f"""
        UPDATE transfers
        SET status = 'CANCELLED', updated_at = now()
        WHERE id = %s AND status = 'PENDING'
        RETURNING {COLUMNS}
        """,  # noqa: S608
        (transfer_id,),
    ).fetchone()


def list_customer_transfers(conn: Conn, customer_id: int, status: str | None) -> list[DictRow]:
    # "%s IS NULL OR status = %s" keeps one static query for both cases.
    # ::text tells PostgreSQL the parameter's type, which it cannot infer from IS NULL.
    return conn.execute(
        f"""
        SELECT {COLUMNS}
        FROM transfers
        WHERE customer_id = %(customer_id)s
          AND (%(status)s::text IS NULL OR status = %(status)s::text)
        ORDER BY created_at DESC, id DESC
        """,  # noqa: S608
        {"customer_id": customer_id, "status": status},
    ).fetchall()
