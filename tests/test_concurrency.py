"""Race conditions, tested with real parallel database connections.

Money systems get retries and double-clicks all the time. These tests start
many requests at the same instant (a Barrier releases all threads together)
and check that the database still ends up correct.
"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import psycopg
import pytest
from psycopg.rows import dict_row

from app import service
from app.errors import status_for
from app.exceptions import DomainError
from app.models import CreateTransferRequest

pytestmark = pytest.mark.db

WORKERS = 10


def run_in_parallel(database, fn):
    """Call fn(conn) from WORKERS threads at once, each with its own connection."""
    barrier = Barrier(WORKERS)

    def worker(_):
        with psycopg.connect(database.conninfo(), autocommit=True, row_factory=dict_row) as conn:
            barrier.wait()
            try:
                return fn(conn)
            except DomainError as exc:
                return exc

    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(worker, range(WORKERS)))


def test_simultaneous_cancels_succeed_exactly_once(database, client, make_transfer):
    transfer_id = make_transfer()["id"]

    results = run_in_parallel(database, lambda conn: service.cancel_transfer(conn, transfer_id))

    successes = [r for r in results if not isinstance(r, DomainError)]
    conflicts = [r for r in results if isinstance(r, DomainError)]
    assert len(successes) == 1
    assert len(conflicts) == WORKERS - 1
    assert {status_for(c) for c in conflicts} == {409}


def test_simultaneous_retries_with_one_key_create_one_transfer(database, conn, people):
    request = CreateTransferRequest(
        customerId=people["alice"], recipientId=people["alice_recipient"], amount="100.00"
    )

    results = run_in_parallel(
        database, lambda c: service.create_transfer(c, request, idempotency_key="double-click")
    )

    assert all(not isinstance(r, DomainError) for r in results), results
    assert sum(not r.replayed for r in results) == 1
    assert len({r.transfer["id"] for r in results}) == 1
    rows = conn.execute("SELECT amount FROM transfers").fetchall()
    assert rows == [{"amount": Decimal("100.00")}]
