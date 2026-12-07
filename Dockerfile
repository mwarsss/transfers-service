# syntax=docker/dockerfile:1

# ---- deps: install locked dependencies into /opt/venv -------------------
FROM python:3.14-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
# --frozen: install exactly what uv.lock says, or fail.
RUN uv sync --frozen --no-dev --no-install-project

# ---- test: dependencies + dev tools + tests (docker compose run tests) ---
FROM deps AS test
RUN uv sync --frozen --no-install-project
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1
COPY app ./app
COPY db ./db
COPY tests ./tests
CMD ["pytest", "-q"]

# ---- runtime: small image, no build tools, non-root ----------------------
FROM python:3.14-slim AS runtime
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN useradd --system --uid 10001 --no-create-home appuser
COPY --from=deps /opt/venv /opt/venv
WORKDIR /app
COPY app ./app
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
# --no-access-log: the app writes its own JSON access log, with request ids.
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
