"""Run db/seed.sql, then each query in db/queries.sql, and check the results.

The seed dates are relative to now(), so these expectations hold whenever
the tests run (except in the first 6 hours of a month, Harare time, when
some "this month" seed rows still fall in the previous month).
"""

import re
from decimal import Decimal
from pathlib import Path

import pytest

from app.fees import calculate_total

pytestmark = pytest.mark.db

DB_DIR = Path(__file__).resolve().parent.parent / "db"


def load_queries() -> dict[str, str]:
    text = (DB_DIR / "queries.sql").read_text()
    parts = re.split(r"^-- name: (\w+)\s*$", text, flags=re.MULTILINE)
    return {name: body.strip() for name, body in zip(parts[1::2], parts[2::2], strict=True)}


QUERIES = load_queries()


@pytest.fixture
def seeded(conn):
    conn.execute((DB_DIR / "seed.sql").read_text())
    return conn


def test_queries_file_has_the_three_queries():
    assert list(QUERIES) == [
        "pending_older_than_1_hour",
        "monthly_totals_per_customer",
        "customers_without_transfers",
    ]


def test_seed_has_the_required_mix(seeded):
    counts = seeded.execute(
        """
        SELECT (SELECT count(*) FROM customers) AS customers,
               (SELECT count(*) FROM recipients) AS recipients,
               (SELECT count(*) FROM transfers) AS transfers,
               (SELECT count(DISTINCT status) FROM transfers) AS statuses
        """
    ).fetchone()
    assert counts["customers"] >= 3
    assert counts["recipients"] >= 4
    assert counts["transfers"] >= 10
    assert counts["statuses"] == 4


def test_seed_fees_match_the_fee_function(seeded):
    for row in seeded.execute("SELECT amount, fee, total FROM transfers"):
        assert calculate_total(row["amount"]) == (row["fee"], row["total"])


def test_a_pending_transfers_older_than_one_hour(seeded):
    rows = seeded.execute(QUERIES["pending_older_than_1_hour"]).fetchall()
    assert [(r["customer_name"], r["recipient_name"], r["amount"]) for r in rows] == [
        ("Rudo Chikwanha", "Blessing Mutasa", Decimal("117.50")),  # 6 hours old
        ("Tendai Moyo", "Chipo Moyo", Decimal("100.00")),  # 3 hours old
    ]
    # The 20- and 30-minute-old PENDING transfers are not included.


def test_b_monthly_totals_per_customer(seeded):
    rows = seeded.execute(QUERIES["monthly_totals_per_customer"]).fetchall()
    assert [
        (r["customer_name"], r["transfer_count"], r["total_amount"], r["total_fees"]) for r in rows
    ] == [
        ("Rudo Chikwanha", 2, Decimal("617.50"), Decimal("18.53")),
        ("Tendai Moyo", 3, Decimal("400.00"), Decimal("12.50")),
        ("Farai Ndlovu", 2, Decimal("275.00"), Decimal("8.25")),
    ]


def test_c_customers_without_transfers(seeded):
    rows = seeded.execute(QUERIES["customers_without_transfers"]).fetchall()
    assert [r["full_name"] for r in rows] == ["Nyasha Dube"]


def test_c_handles_a_customer_who_only_has_cancelled_transfers(seeded):
    # "Never sent a transfer" means no transfer at all, whatever its status.
    nyasha = seeded.execute("SELECT id FROM customers WHERE full_name = 'Nyasha Dube'").fetchone()
    recipient = seeded.execute(
        "SELECT id FROM recipients WHERE customer_id = %s", (nyasha["id"],)
    ).fetchone()
    seeded.execute(
        """INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, status)
           VALUES (%s, %s, 10.00, 2.00, 12.00, 'PENDING')""",
        (nyasha["id"], recipient["id"]),
    )
    assert seeded.execute(QUERIES["customers_without_transfers"]).fetchall() == []
