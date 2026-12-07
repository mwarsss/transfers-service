"""Connection pool and the per-request connection dependency."""

from fastapi import Request
from psycopg import Connection
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from app.config import Settings

Pool = ConnectionPool[Connection[TupleRow]]


def create_pool(settings: Settings) -> Pool:
    return ConnectionPool(
        settings.conninfo(),
        min_size=settings.pool_min_size,
        max_size=settings.pool_max_size,
        timeout=settings.db_timeout_seconds,  # max wait for a free connection
        # autocommit: every statement commits by itself. Each operation is a
        # single atomic statement, so no explicit transactions are needed;
        # multi-statement work would opt in with `with conn.transaction():`.
        kwargs={"autocommit": True},
        # Test each connection before handing it out and replace dead ones.
        # Measured trade-off: this costs ~20% of single-worker throughput, but
        # without it ~10 requests fail with 503 after every database restart,
        # one per stale pooled connection. For money, availability wins; more
        # workers (WEB_CONCURRENCY) buy back far more throughput than this costs.
        check=ConnectionPool.check_connection,
        open=False,
    )


def get_pool(request: Request) -> Pool:
    """Endpoints borrow a connection with `with pool.connection() as conn:` inside
    their body. FastAPI validates the request before running the body, so
    invalid input is rejected without ever touching the database, and the
    connection goes back to the pool as soon as the work is done."""
    pool: Pool = request.app.state.pool
    return pool
