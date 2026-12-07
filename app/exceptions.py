"""Business-rule failures, independent of HTTP.

The service layer raises these; app/errors.py is the only place that turns
them into status codes. Each class carries a stable machine-readable `code`.
"""


class DomainError(Exception):
    code = "DOMAIN_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# The request names something that does not exist or is not allowed (-> 400).
class InvalidTransferRequest(DomainError):
    code = "INVALID_TRANSFER"


class UnknownCustomer(InvalidTransferRequest):
    code = "CUSTOMER_NOT_FOUND"


class RecipientNotOwned(InvalidTransferRequest):
    code = "RECIPIENT_NOT_FOUND"


# The resource in the URL does not exist (-> 404).
class NotFound(DomainError):
    code = "NOT_FOUND"


class TransferNotFound(NotFound):
    code = "TRANSFER_NOT_FOUND"


class CustomerNotFound(NotFound):
    code = "CUSTOMER_NOT_FOUND"


# The request is valid but conflicts with the resource's current state (-> 409).
class TransferNotCancellable(DomainError):
    code = "TRANSFER_NOT_CANCELLABLE"


# An Idempotency-Key was reused for a different request (-> 422, per the IETF draft).
class IdempotencyKeyReused(DomainError):
    code = "IDEMPOTENCY_KEY_REUSED"
