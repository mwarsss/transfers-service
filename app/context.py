"""Per-request context, readable from anywhere without passing it around.

A ContextVar is safe under concurrency: each request (and the worker thread
FastAPI runs a sync endpoint in) sees its own value.
"""

from contextvars import ContextVar

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
