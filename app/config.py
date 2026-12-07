"""Settings, read from environment variables only (twelve-factor style)."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from psycopg.conninfo import make_conninfo


@dataclass(frozen=True)
class Settings:
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str = field(repr=False)  # keep the password out of logs and tracebacks
    pool_min_size: int = 1
    pool_max_size: int = 10
    db_timeout_seconds: float = 5.0
    max_body_bytes: int = 16 * 1024  # a transfer request is ~100 bytes
    statement_timeout_ms: int = 5000

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        missing = [k for k in ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD") if not env.get(k)]
        if missing:
            raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")
        return cls(
            db_host=env["DB_HOST"],
            db_port=int(env.get("DB_PORT", "5432")),
            db_name=env["DB_NAME"],
            db_user=env["DB_USER"],
            db_password=env["DB_PASSWORD"],
            pool_min_size=int(env.get("DB_POOL_MIN_SIZE", "1")),
            pool_max_size=int(env.get("DB_POOL_MAX_SIZE", "10")),
            db_timeout_seconds=float(env.get("DB_TIMEOUT_SECONDS", "5")),
            max_body_bytes=int(env.get("MAX_BODY_BYTES", str(16 * 1024))),
            statement_timeout_ms=int(env.get("DB_STATEMENT_TIMEOUT_MS", "5000")),
        )

    def conninfo(self) -> str:
        # make_conninfo quotes each value, so a password with spaces or symbols is safe.
        return make_conninfo(
            host=self.db_host,
            port=self.db_port,
            dbname=self.db_name,
            user=self.db_user,
            password=self.db_password,
            connect_timeout=max(1, int(self.db_timeout_seconds)),
            application_name="transfers-service",
            # Server-side limits, so a stuck query or an abandoned transaction
            # cannot hold a pooled connection (or row locks) forever.
            options=(
                f"-c statement_timeout={self.statement_timeout_ms} "
                f"-c idle_in_transaction_session_timeout={self.statement_timeout_ms * 2}"
            ),
        )
