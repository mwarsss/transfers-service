"""Applied to every HTTP response:

- X-Request-ID: taken from the client if it is short and safe, otherwise
  generated. It is echoed in the response, in every log line and in error
  bodies, so one failed call can be traced end to end. Unsafe values are
  replaced so a client cannot inject fake lines into our logs.
- Security headers: this is a JSON API holding account data, so responses
  are never cached, never sniffed as another content type and never framed.
  HSTS belongs on the TLS terminator (load balancer) in front of the API.
- One structured access-log line per request, with its duration.
- A request body size cap (413), checked on the declared Content-Length and
  again on the bytes actually streamed, so a chunked upload without a
  Content-Length cannot bypass it. (FastAPI's built-in `max_body_size` runs
  outside user middleware and answers in plain text, which would skip the
  headers above and the JSON error format, so the cap lives here.)
- A last-resort 500 that still carries the headers above and never leaks
  internals. It is handled here because Starlette's own catch-all also runs
  outside user middleware.
"""

import logging
import re
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.context import request_id_var
from app.errors import error_response

_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
}
# The API serves only JSON, so it may load nothing. The /docs pages load
# Swagger UI from a CDN with an inline script, so they are exempt.
API_CSP = "default-src 'none'; frame-ancestors 'none'"
DOCS_PATHS = ("/docs", "/redoc")

access_log = logging.getLogger("transfers.access")
logger = logging.getLogger("transfers")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_headers = Headers(scope=scope)
        incoming = request_headers.get("x-request-id", "")
        request_id = incoming if _SAFE_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        path: str = scope["path"]
        status = 500
        started = False
        start = time.perf_counter()

        async def send_with_headers(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                if not path.startswith(DOCS_PATHS):
                    headers.setdefault("Content-Security-Policy", API_CSP)
            await send(message)

        received = 0

        async def receive_with_limit() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    # FastAPI re-raises HTTPException from body reading, so this
                    # reaches the normal handler and becomes a JSON 413.
                    raise HTTPException(413, "Request body is too large.")
            return message

        try:
            declared = request_headers.get("content-length", "")
            if declared.isdigit() and int(declared) > self.max_body_bytes:
                response = error_response(413, "PAYLOAD_TOO_LARGE", "Request body is too large.")
                await response(scope, receive, send_with_headers)
            else:
                await self.app(scope, receive_with_limit, send_with_headers)
        except Exception:
            logger.exception("unhandled error")
            if started:  # too late to send an error response; the server closes the connection
                raise
            response = error_response(500, "INTERNAL_ERROR", "Something went wrong on our side.")
            await response(scope, receive, send_with_headers)
        finally:
            # Successful health checks (every few seconds from Docker or a load
            # balancer) would drown out real traffic, so they are not logged.
            if not (path == "/health" and status == 200):
                _log_access(scope["method"], path, status, start)
            request_id_var.reset(token)


def _log_access(method: str, path: str, status: int, start: float) -> None:
    access_log.info(
        "%s %s %s",
        method,
        path,
        status,
        extra={
            "method": method,
            "path": path,
            "status": status,
            "duration_ms": round((time.perf_counter() - start) * 1000, 2),
        },
    )
