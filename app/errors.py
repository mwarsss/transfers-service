"""One error format for every failure:

    {"error": {"code": "VALIDATION_ERROR", "message": "...", "details": [...],
               "requestId": "..."}}

`code` is stable, for programs; `message` is for people; `requestId` matches
the X-Request-ID header and the server logs, for support.
"""

import logging
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.context import request_id_var
from app.exceptions import (
    DomainError,
    IdempotencyKeyReused,
    InvalidTransferRequest,
    NotFound,
    TransferNotCancellable,
)

logger = logging.getLogger("transfers")

# The one place business-rule failures become HTTP status codes.
# Subclasses inherit their parent's status (UnknownCustomer -> 400).
DOMAIN_STATUS: dict[type[DomainError], int] = {
    InvalidTransferRequest: 400,
    NotFound: 404,
    TransferNotCancellable: 409,
    IdempotencyKeyReused: 422,
}


def status_for(exc: DomainError) -> int:
    for cls in type(exc).__mro__:
        if cls in DOMAIN_STATUS:
            return DOMAIN_STATUS[cls]
    return 500  # an unmapped DomainError is our bug, not the client's (a test guards this)


def error_response(
    status_code: int, code: str, message: str, details: list[dict[str, str]] | None = None
) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message}
    if details:
        body["details"] = details
    body["requestId"] = request_id_var.get()
    return JSONResponse(status_code=status_code, content={"error": body})


def _describe(error: Any) -> dict[str, str]:
    """Turn one pydantic error into {"field": ..., "message": ...}."""
    location = [str(part) for part in error.get("loc", ())]
    source = location[0] if location else ""
    field = ".".join(location[1:])

    if error.get("type") == "json_invalid":
        return {"field": "body", "message": "request body is not valid JSON"}
    if error.get("type") == "missing" and location == ["body"]:
        return {"field": "body", "message": "a JSON request body is required"}
    if source == "body" and field == "" and error.get("type") == "model_attributes_type":
        return {"field": "body", "message": "request body must be a JSON object"}

    message = str(error.get("msg", "invalid value")).removeprefix("Value error, ")
    # "amount: amount must be ..." reads badly; drop the repeated field name.
    message = message.removeprefix(f"{field} ")
    if error.get("type") == "extra_forbidden":
        message = "unknown field"
    return {"field": field or source, "message": message}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    def handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return error_response(status_for(exc), exc.code, exc.message)

    # FastAPI answers invalid input with 422 by default; the brief asks for 400.
    @app.exception_handler(RequestValidationError)
    def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [_describe(e) for e in exc.errors()]
        summary = "; ".join(f"{d['field']}: {d['message']}" for d in details)
        return error_response(400, "VALIDATION_ERROR", f"Invalid request. {summary}", details)

    # Unknown routes (404) and wrong methods (405) use the same format.
    @app.exception_handler(StarletteHTTPException)
    def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            413: "PAYLOAD_TOO_LARGE",
        }.get(exc.status_code, "HTTP_ERROR")
        response = error_response(exc.status_code, code, str(exc.detail))
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    @app.exception_handler(PoolTimeout)
    @app.exception_handler(psycopg.OperationalError)
    def handle_db_unavailable(_: Request, exc: Exception) -> JSONResponse:
        logger.error("database unavailable: %s", exc)
        return error_response(503, "SERVICE_UNAVAILABLE", "The database is unavailable. Try again.")

    # Anything else becomes a generic 500 in app/middleware.py, which logs the
    # details for us and never leaks SQL or stack traces to the client.
