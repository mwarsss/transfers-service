"""Business rules for transfers. Routes handle HTTP; this module decides what happens."""

from dataclasses import dataclass

from psycopg import errors

from app import repository as repo
from app.errors import ApiError
from app.fees import calculate_total
from app.models import CreateTransferRequest
from app.repository import Conn


@dataclass(frozen=True)
class CreateResult:
    transfer: dict
    replayed: bool  # True when an earlier request with the same Idempotency-Key is returned


def create_transfer(
    conn: Conn, request: CreateTransferRequest, idempotency_key: str | None
) -> CreateResult:
    fee, total = calculate_total(request.amount)

    try:
        with conn.transaction():
            if not repo.customer_exists(conn, request.customer_id):
                raise ApiError(
                    400, "CUSTOMER_NOT_FOUND", f"Customer {request.customer_id} does not exist."
                )
            if not repo.recipient_belongs_to(conn, request.recipient_id, request.customer_id):
                raise ApiError(
                    400,
                    "RECIPIENT_NOT_FOUND",
                    f"Recipient {request.recipient_id} is not a saved recipient "
                    f"of customer {request.customer_id}.",
                )
            row = repo.insert_transfer(
                conn,
                customer_id=request.customer_id,
                recipient_id=request.recipient_id,
                amount=request.amount,
                fee=fee,
                total=total,
                idempotency_key=idempotency_key,
            )
    except errors.ForeignKeyViolation:
        # The customer or recipient was deleted between our check and the insert.
        # The composite foreign key caught it; report it like the checks above.
        raise ApiError(
            400, "RECIPIENT_NOT_FOUND", "The customer or recipient no longer exists."
        ) from None

    if row is not None:
        return CreateResult(row, replayed=False)

    # The key was used before: same request -> return the original transfer;
    # different request -> refuse (IETF Idempotency-Key draft: 422).
    existing = repo.get_transfer_by_idempotency_key(conn, request.customer_id, idempotency_key)
    if existing is None:  # pragma: no cover - the row cannot vanish: transfers are never deleted
        raise RuntimeError("idempotency conflict without an existing transfer")
    if (existing["recipient_id"], existing["amount"]) != (request.recipient_id, request.amount):
        raise ApiError(
            422,
            "IDEMPOTENCY_KEY_REUSED",
            "This Idempotency-Key was already used for a different transfer. "
            "Use a new key for a new transfer.",
        )
    return CreateResult(existing, replayed=True)


def get_transfer(conn: Conn, transfer_id: int) -> dict:
    row = repo.get_transfer(conn, transfer_id)
    if row is None:
        raise ApiError(404, "TRANSFER_NOT_FOUND", f"Transfer {transfer_id} does not exist.")
    return row


def cancel_transfer(conn: Conn, transfer_id: int) -> dict:
    row = repo.cancel_if_pending(conn, transfer_id)
    if row is not None:
        return row
    # Nothing was updated: find out why, to return the right status code.
    current = get_transfer(conn, transfer_id)  # raises 404 if it does not exist
    raise ApiError(
        409,
        "TRANSFER_NOT_CANCELLABLE",
        f"Transfer {transfer_id} is {current['status']}; only PENDING transfers can be cancelled.",
    )


def list_customer_transfers(conn: Conn, customer_id: int, status: str | None) -> list[dict]:
    if not repo.customer_exists(conn, customer_id):
        raise ApiError(404, "CUSTOMER_NOT_FOUND", f"Customer {customer_id} does not exist.")
    return repo.list_customer_transfers(conn, customer_id, status)
