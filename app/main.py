"""HTTP layer. Run with: uvicorn --factory app.main:create_app"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, Path, Query, Response
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from psycopg_pool import PoolTimeout

from app import repository as repo
from app import service
from app.config import Settings
from app.db import Pool, create_pool, get_pool
from app.errors import register_error_handlers
from app.log import configure_logging
from app.middleware import RequestContextMiddleware
from app.models import (
    BIGINT_MAX,
    CreateTransferRequest,
    Transfer,
    TransferList,
    TransferStatus,
)
from app.repository import TransferRecord

router = APIRouter()


def to_response(record: TransferRecord) -> Transfer:
    return Transfer.model_validate(record, from_attributes=True)


PoolDep = Annotated[Pool, Depends(get_pool)]
TransferId = Annotated[int, Path(gt=0, le=BIGINT_MAX)]
CustomerId = Annotated[int, Path(gt=0, le=BIGINT_MAX)]
IdempotencyKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=255,
        pattern=r"^[\x21-\x7E]+$",  # visible ASCII, no spaces
        description="Optional. Retrying with the same key returns the original transfer.",
    ),
]


@router.get("/health", tags=["ops"])
def health(pool: PoolDep) -> JSONResponse:
    try:
        with pool.connection(timeout=2) as conn:
            repo.ping(conn)
    except (PoolTimeout, OperationalError):
        return JSONResponse(status_code=503, content={"status": "error", "database": "unreachable"})
    return JSONResponse(content={"status": "ok"})


@router.post("/transfers", status_code=201, response_model=Transfer, tags=["transfers"])
def create_transfer(
    body: CreateTransferRequest,
    response: Response,
    pool: PoolDep,
    idempotency_key: IdempotencyKey = None,
) -> Transfer:
    with pool.connection() as conn:
        result = service.create_transfer(conn, body, idempotency_key)
    if result.replayed:
        response.status_code = 200  # nothing new was created
        response.headers["Idempotent-Replayed"] = "true"
    response.headers["Location"] = f"/transfers/{result.transfer.id}"
    return to_response(result.transfer)


@router.get("/transfers/{transfer_id}", response_model=Transfer, tags=["transfers"])
def get_transfer(transfer_id: TransferId, pool: PoolDep) -> Transfer:
    with pool.connection() as conn:
        return to_response(service.get_transfer(conn, transfer_id))


@router.patch("/transfers/{transfer_id}/cancel", response_model=Transfer, tags=["transfers"])
def cancel_transfer(transfer_id: TransferId, pool: PoolDep) -> Transfer:
    with pool.connection() as conn:
        return to_response(service.cancel_transfer(conn, transfer_id))


@router.get("/customers/{customer_id}/transfers", response_model=TransferList, tags=["transfers"])
def list_customer_transfers(
    customer_id: CustomerId,
    pool: PoolDep,
    status: Annotated[TransferStatus | None, Query()] = None,
) -> TransferList:
    with pool.connection() as conn:
        transfers = service.list_customer_transfers(
            conn, customer_id, status.value if status else None
        )
    return TransferList(
        customer_id=customer_id,
        count=len(transfers),
        transfers=[to_response(t) for t in transfers],
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    configure_logging()
    pool = create_pool(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # wait=False: the API starts even if the database is still booting;
        # /health reports 503 until it is reachable.
        pool.open(wait=False)
        yield
        pool.close()

    app = FastAPI(
        title="Transfers service",
        version="0.1.0",
        description="Send USD to saved recipients. Fee: 3% (minimum USD 2.00).",
        lifespan=lifespan,
    )
    app.state.pool = pool
    register_error_handlers(app)
    app.add_middleware(RequestContextMiddleware, max_body_bytes=settings.max_body_bytes)
    app.include_router(router)
    return app
