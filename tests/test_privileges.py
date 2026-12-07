"""The API's database account can do its job and nothing more."""

import pytest
from psycopg import errors

pytestmark = pytest.mark.db


@pytest.fixture
def transfer_id(conn, people) -> int:
    return conn.execute(
        """INSERT INTO transfers (customer_id, recipient_id, amount, fee, total)
           VALUES (%s, %s, 100.00, 3.00, 103.00) RETURNING id""",
        (people["alice"], people["alice_recipient"]),
    ).fetchone()["id"]


def test_app_user_is_not_a_superuser(app_conn):
    row = app_conn.execute(
        "SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    assert row == {"rolsuper": False, "rolcreatedb": False, "rolcreaterole": False}


def test_app_user_can_do_what_the_api_needs(app_conn, people, transfer_id):
    assert app_conn.execute("SELECT count(*) AS n FROM customers").fetchone()["n"] == 3
    assert app_conn.execute("SELECT count(*) AS n FROM recipients").fetchone()["n"] == 2
    app_conn.execute(
        """INSERT INTO transfers (customer_id, recipient_id, amount, fee, total)
           VALUES (%s, %s, 50.00, 2.00, 52.00)""",
        (people["alice"], people["alice_recipient"]),
    )
    app_conn.execute(
        "UPDATE transfers SET status = 'CANCELLED', updated_at = now() WHERE id = %s",
        (transfer_id,),
    )


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM transfers",
        "TRUNCATE transfers",
        "UPDATE transfers SET amount = 999.00, total = 1002.00",
        "UPDATE transfers SET customer_id = customer_id",
        "INSERT INTO customers (full_name, email) VALUES ('X', 'x@example.com')",
        "UPDATE customers SET email = 'stolen@example.com'",
        "DELETE FROM recipients",
        "DROP TABLE transfers",
        "ALTER TABLE transfers DISABLE TRIGGER transfers_guard_update",
        "CREATE TABLE evil (id int)",
    ],
)
def test_app_user_cannot_destroy_or_rewrite_data(app_conn, transfer_id, statement):
    with pytest.raises(errors.InsufficientPrivilege):
        app_conn.execute(statement)
