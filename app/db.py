"""Connection pool and the per-request connection dependency."""

from fastapi import Request
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import Settings


def create_pool(settings: Settings) -> ConnectionPool:
    return ConnectionPool(
        settings.conninfo(),
        min_size=settings.pool_min_size,
        max_size=settings.pool_max_size,
        timeout=settings.db_timeout_seconds,  # max wait for a free connection
        # autocommit: a lone statement commits by itself, and multi-statement
        # work opts in with an explicit `with conn.transaction():` block, so
        # every transaction boundary is visible in the code.
        kwargs={"autocommit": True, "row_factory": dict_row},
        check=ConnectionPool.check_connection,  # drop dead connections (e.g. after a DB restart)
        open=False,
    )


def get_pool(request: Request) -> ConnectionPool:
    """Endpoints borrow a connection with `with pool.connection() as conn:` inside
    their body. FastAPI validates the request before running the body, so
    invalid input is rejected without ever touching the database, and the
    connection goes back to the pool as soon as the work is done."""
    return request.app.state.pool
