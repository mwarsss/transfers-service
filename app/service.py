"""Business rules for transfers. Routes handle HTTP; this module decides what happens."""

from dataclasses import dataclass

from psycopg import errors

from app import repository as repo
from app.exceptions import (
    CustomerNotFound,
    IdempotencyKeyReused,
    RecipientNotOwned,
    TransferNotCancellable,
    TransferNotFound,
    UnknownCustomer,
)
from app.fees import calculate_total
from app.models import CreateTransferRequest
from app.repository import Conn, TransferRecord


@dataclass(frozen=True)
class CreateResult:
    transfer: TransferRecord
    replayed: bool  # True when an earlier request with the same Idempotency-Key is returned


def create_transfer(
    conn: Conn, request: CreateTransferRequest, idempotency_key: str | None
) -> CreateResult:
    fee, total = calculate_total(request.amount)

    try:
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
        # Only possible if the recipient is deleted while we insert; the
        # composite foreign key catches it.
        raise RecipientNotOwned("The customer or recipient no longer exists.") from None

    if row is not None:
        return CreateResult(row, replayed=False)  # the hot path: one round trip
    return _explain_no_insert(conn, request, idempotency_key)


def _explain_no_insert(
    conn: Conn, request: CreateTransferRequest, idempotency_key: str | None
) -> CreateResult:
    """The insert created nothing. Work out why: an idempotent retry, or a bad request."""
    if idempotency_key is not None:
        existing = repo.get_transfer_by_idempotency_key(conn, request.customer_id, idempotency_key)
        if existing is not None:
            # Same request -> return the original; different -> refuse (IETF draft: 422).
            same = (existing.recipient_id, existing.amount) == (
                request.recipient_id,
                request.amount,
            )
            if not same:
                raise IdempotencyKeyReused(
                    "This Idempotency-Key was already used for a different transfer. "
                    "Use a new key for a new transfer."
                )
            return CreateResult(existing, replayed=True)

    if not repo.customer_exists(conn, request.customer_id):
        raise UnknownCustomer(f"Customer {request.customer_id} does not exist.")
    raise RecipientNotOwned(
        f"Recipient {request.recipient_id} is not a saved recipient "
        f"of customer {request.customer_id}."
    )


def get_transfer(conn: Conn, transfer_id: int) -> TransferRecord:
    row = repo.get_transfer(conn, transfer_id)
    if row is None:
        raise TransferNotFound(f"Transfer {transfer_id} does not exist.")
    return row


def cancel_transfer(conn: Conn, transfer_id: int) -> TransferRecord:
    row = repo.cancel_if_pending(conn, transfer_id)
    if row is not None:
        return row
    # Nothing was updated: find out why, to return the right status code.
    current = get_transfer(conn, transfer_id)  # raises 404 if it does not exist
    raise TransferNotCancellable(
        f"Transfer {transfer_id} is {current.status}; only PENDING transfers can be cancelled.",
    )


def list_customer_transfers(
    conn: Conn, customer_id: int, status: str | None
) -> list[TransferRecord]:
    if not repo.customer_exists(conn, customer_id):
        raise CustomerNotFound(f"Customer {customer_id} does not exist.")
    return repo.list_customer_transfers(conn, customer_id, status)
