# Transfers service

First version of a USD transfers service. Customers send money to their saved
recipients. The fee is 3% of the amount, with a minimum of USD 2.00, and the
customer pays amount + fee. Amounts must be between USD 10 and USD 1,000.

**Stack:** Python 3.14, FastAPI, PostgreSQL 17 (psycopg 3, plain SQL, no ORM),
pytest, mypy (strict), Docker Compose, GitHub Actions.

| Task | Where |
|---|---|
| 1. Database | [`db/schema.sql`](db/schema.sql), [`db/seed.sql`](db/seed.sql), [`db/queries.sql`](db/queries.sql) |
| 2. Fee fix | [`app/fees.py`](app/fees.py), [`tests/test_fees.py`](tests/test_fees.py) |
| 3. API + tests | [`app/`](app), [`tests/`](tests) |
| 4. Run anywhere | [`Dockerfile`](Dockerfile), [`docker-compose.yml`](docker-compose.yml), [`.env.example`](.env.example), [`.github/workflows/ci.yml`](.github/workflows/ci.yml), [`.github/dependabot.yml`](.github/dependabot.yml) |
| 5. Presentation | [`scripts/demo.sh`](scripts/demo.sh) |

**Status:** Tasks 1 to 4 are complete. Not built, by choice: a web or mobile
UI, authentication and pagination (see [What I would do next](#what-i-would-do-next)).

## Where I focused, and why

**Backend, data integrity and security.** A service that moves money has to
stay correct when things go wrong: bad input, a client that retries, two
requests at the same moment, a database that goes away, or an attacker who
finds a bug. So I put most of my time there:

- **The database enforces the money rules itself**, not only the API. CHECK
  constraints cover the amount range, the minimum fee and `total = amount + fee`.
  A composite foreign key makes it impossible to store a transfer to a
  recipient owned by a different customer. A trigger makes a transfer
  immutable once it leaves `PENDING`: its status is final, and amount, fee,
  total and parties never change after creation.
- **Exact money.** `Decimal` in Python and `NUMERIC(12,2)` in PostgreSQL,
  rounded half-up to the cent. Amounts travel as JSON strings (`"103.00"`), so
  clients never parse money into a float.
- **No race conditions.** Cancelling is a single conditional `UPDATE ... WHERE
  status = 'PENDING'`, so ten simultaneous cancels succeed exactly once. A test
  proves it with real parallel connections.
- **Safe retries.** `POST /transfers` takes an optional `Idempotency-Key`
  header. A retry with the same key returns the original transfer instead of
  charging twice. This follows the IETF Idempotency-Key draft, the same idea as
  Revolut's `request_id` and Stripe's `Idempotency-Key`.
- **Least privilege, in depth.** The API never connects as the database
  owner. Its account can read customers and recipients, insert transfers and
  change only a transfer's `status`. It has no DELETE, no TRUNCATE and no DDL,
  so even a compromised API could not erase or rewrite money history. Details
  under [Security](#security).
- **Tests against a real PostgreSQL**, not mocks, because most of the
  guarantees above live in the database. The tests run the API under the same
  least-privilege account, so a missing grant fails a test, not production.
  They cover every endpoint, constraint, grant, SQL query and race condition.

The web and mobile parts got the minimum. FastAPI generates interactive API docs at
`/docs`, and `scripts/demo.sh` drives the API from the terminal.

## Quick start

You need Docker with Docker Compose.

```bash
cp .env.example .env          # local-only settings; .env is git-ignored
docker compose up --build     # PostgreSQL + schema + sample data + API
```

The API runs at <http://localhost:8000>, with interactive docs at
<http://localhost:8000/docs>.

```bash
curl http://localhost:8000/health        # {"status":"ok"}
./scripts/demo.sh                        # create, invalid, cancel, the 3 queries
```

`.env` holds two database accounts: the owner (creates the schema and loads
the sample data) and the least-privilege account the API uses. It also sets
`WEB_CONCURRENCY`, the number of API worker processes.

The schema, sample data and API account are created the first time the
database volume is initialised. To start again from a clean, freshly seeded
database (also needed after changing `.env`):

```bash
docker compose down -v && docker compose up --build
```

## Running the tests

**In Docker (nothing else to install):**

```bash
docker compose run --rm --build tests
```

`--build` matters: without it, Compose reuses a test image built earlier and
would test old code.

**Locally**, with [uv](https://docs.astral.sh/uv/) and any PostgreSQL server:

```bash
uv sync
uv run pytest tests/test_fees.py         # unit tests only, no database needed
DB_HOST=localhost DB_PORT=5432 DB_NAME=transfers DB_USER=<owner> DB_PASSWORD=... uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy   # lint, format, types
```

The tests need a PostgreSQL account that can create databases and roles (the
owner). They create and use their own database, `<DB_NAME>_test`, rebuilt on
every run, so they never touch the data the API serves. They also create a
throwaway login in the API's least-privilege group and run the API as that
login.

CI (`.github/workflows/ci.yml`) runs on every push:

1. ruff (lint and format), `mypy --strict`, and zizmor (a security linter for
   the workflow itself)
2. the full test suite against PostgreSQL
3. `pip-audit` of the locked dependencies against known vulnerabilities
4. the Compose stack, built and started exactly as this README says, then
   smoke-tested over HTTP, plus the SQL queries and the containerised tests

## API

| Method & path | Success | Errors |
|---|---|---|
| `GET /health` | `200 {"status":"ok"}` | `503` if the database is unreachable |
| `POST /transfers` | `201` + transfer, `Location` header | `400` invalid input, unknown customer, or recipient not theirs; `422` idempotency key reused for a different transfer |
| `GET /transfers/{id}` | `200` + transfer | `404` not found, `400` invalid id |
| `PATCH /transfers/{id}/cancel` | `200` + cancelled transfer | `409` not `PENDING`, `404` not found |
| `GET /customers/{id}/transfers?status=` | `200 {"customerId", "count", "transfers": [...]}` newest first | `404` unknown customer, `400` invalid status |

```bash
curl -X POST http://localhost:8000/transfers \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: order-2026-0001' \
  -d '{"customerId": 1, "recipientId": 1, "amount": "117.50"}'
```

```json
{"id":13,"customerId":1,"recipientId":1,"amount":"117.50","fee":"3.53","total":"121.03",
 "currency":"USD","status":"PENDING","createdAt":"2026-12-07T19:53:05.750347Z",
 "updatedAt":"2026-12-07T19:53:05.750347Z"}
```

Every error has the same shape, with a stable `code` for programs, a
`message` for people, and the `requestId` that also appears in the
`X-Request-ID` response header and the server logs:

```json
{"error":{"code":"VALIDATION_ERROR","message":"Invalid request. amount: must be between 10.00 and 1000.00 USD",
 "details":[{"field":"amount","message":"must be between 10.00 and 1000.00 USD"}],
 "requestId":"3f0c9a1e5b7d4c2a8e6f1b0d9c8a7e6f"}}
```

## Architecture

```
HTTP ─▶ middleware.py   request id, security headers, body cap, access log, safe 500
        main.py         routes: parse and validate input, call the service, shape the response
        service.py      business rules; raises domain exceptions (exceptions.py)
        repository.py   all SQL, parameterised; returns typed, immutable TransferRecord rows
        PostgreSQL      constraints, composite FK, lifecycle trigger, grants: the last line of defence
```

- **Each layer has one job.** Routes know HTTP but no SQL. The service knows the
  rules but no HTTP: it raises `TransferNotCancellable`, and `errors.py` is the
  single place that maps it to `409`. The repository knows SQL but no rules.
- **One round trip per request on the hot path.** Creating a transfer is a
  single `INSERT … SELECT FROM recipients … ON CONFLICT DO NOTHING`. It inserts
  only if the recipient belongs to the customer, and it can't create a
  duplicate for an idempotency key. One statement is atomic, so there's no
  check-then-insert gap. Extra lookups run only to explain a refusal.
- **Typed end to end.** Pydantic validates input, rows are dataclasses, and
  `mypy --strict` passes with no `type: ignore`.

## Security

| Layer | Control |
|---|---|
| Database | The API's account has only `SELECT`/`INSERT`, plus `UPDATE (status, updated_at)` on transfers. No DELETE, TRUNCATE or DDL, and it isn't the owner. Tests prove each refusal. |
| Database | A trigger makes a transfer immutable after creation (only the status may change, and only out of `PENDING`). CHECK constraints and a composite FK enforce the money rules even for direct SQL. |
| Database | `statement_timeout` and `idle_in_transaction_session_timeout` on API connections. |
| Queries | Every value is a bound parameter; no user input is ever formatted into SQL. |
| Input | Strict validation: no type coercion for ids, no unknown fields, plain-decimal money only, and ids capped at the `BIGINT` range. Invalid input is a `400` before the database is touched. |
| HTTP | `Cache-Control: no-store`, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, CORP, and a deny-all CSP on API responses. 16 KiB body cap (`413`), checked on both the declared and the streamed size. |
| HTTP | Client-supplied `X-Request-ID` values are accepted only if short and alphanumeric, so they can't inject log lines. 500s never include internals. |
| Container | Non-root user, read-only filesystem, all Linux capabilities dropped, `no-new-privileges`. The database port isn't published. |
| Secrets | Nothing real is committed. Compose refuses to start without a `.env`, and the password is excluded from the settings `repr`. |
| Supply chain | Locked dependencies (`uv.lock`), images pinned by digest, actions pinned by commit SHA (a tag can be repointed: 76 of 77 `trivy-action` tags were in March 2026), `pip-audit` in CI, and Dependabot configured for updates (paused until this submission is reviewed; it ignores major image upgrades, which need a migration). |

## Performance

Measured on the Compose stack on a 12-core laptop with
[oha](https://github.com/hatoo/oha) (32 concurrent connections, thousands of
requests per run):

| Change | `GET /transfers/{id}` | `POST /transfers` |
|---|---|---|
| First version | 782 req/s | 355 req/s |
| One-statement create (was 5 round trips) | | 644 req/s |
| + hardening middleware | ~700 req/s | ~610 req/s |
| + uvloop and httptools | ~800 req/s | ~680 req/s |
| 2 workers (default, `WEB_CONCURRENCY=2`) | ~1,300 req/s | ~1,050 req/s |
| 4 workers | ~2,040 req/s | ~1,400 req/s |

The hardening middleware costs about 10% of single-worker throughput, which I
judged worth it. One trade-off is deliberate: the pool tests each
connection before using it, which costs about 20% of single-worker
throughput. Without that test, about 10 requests fail with a `503` after every
database restart. I kept the test, because for money availability wins and
extra workers buy back far more than it costs.

## The fee bug (Task 2)

`app/fees.py` explains each problem in the original function:

1. `amount * 0.3` charged 30% instead of 3%.
2. `fee == 2` compared instead of assigning, so the minimum never applied.
3. `round(fee)` rounded to whole dollars.
4. Float arithmetic: `117.50 * 0.03` prints as `3.525` but is really stored
   as `3.52499999999999991…` (see `Decimal(117.5 * 0.03)`), so
   `round(x, 2)` gives 3.52 instead of 3.53. Python's `round` also uses
   banker's rounding (half to even), which is not how money is rounded.
5. Nothing rejected amounts outside 10 to 1,000.

The fix uses `Decimal`, `ROUND_HALF_UP` to the cent, and `max(fee, 2.00)`.
Besides the five cases in the table, `tests/test_fees.py` checks **every valid
amount** (10.00 to 1000.00, all 99,001 values) against an independent
integer-cents formula.

## Database (Task 1)

- `db/schema.sql`: tables, constraints, indexes and the lifecycle trigger.
- `db/seed.sql`: 4 customers, 6 recipients, 12 transfers in all four statuses.
  Dates are relative to the moment the seed runs, so the "this month" query
  always has data.
- `db/queries.sql`: (a) PENDING transfers older than 1 hour, (b) totals per
  customer this month, (c) customers who have never sent a transfer.
  `tests/test_queries.py` runs each one against the seed data and checks the
  result.

Run the queries on the running stack:

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /queries/queries.sql'
```

## Assumptions

- **Fee rounding:** 3% rounded half-up to the cent, then the USD 2.00 minimum
  applies. The 10 and 1,000 limits are inclusive, and amounts with fractions
  of a cent are rejected, not rounded.
- **"This month"** (query b) is the calendar month in Harare time
  (Africa/Harare, UTC+2). Only `PENDING` and `PAID` transfers count:
  `FAILED` and `CANCELLED` moved no money and earned no fee. One line in the
  query changes this.
- **"Never sent a transfer"** (query c) means no transfer of any status.
- **Unknown customer, or a recipient not owned by the customer**, on
  `POST /transfers` returns `400`, as the brief says for invalid input. On
  `GET /customers/{id}/transfers` an unknown customer is a `404`.
- **No authentication.** The brief defines none, so `customerId` comes from
  the request body. In production it would come from the authenticated
  session, and customers could only see their own transfers.
- **Idempotency replays** return `200` with an `Idempotent-Replayed: true`
  header, so a client can tell nothing new was created. Keys are scoped per
  customer.
- **Status changes other than cancel** (to `PAID` or `FAILED`) would come from
  the payment processor. They are out of scope, but the trigger already
  allows only `PENDING → PAID | FAILED | CANCELLED`.

## What I would do next

1. **Authentication and authorisation:** take the customer from a token and
   stop customers reading each other's transfers. Today, ids are sequential
   and guessable.
2. **Pagination** for `GET /customers/{id}/transfers`, keyset-based on
   `(created_at, id)`. The response is already an object, so this will not
   break clients.
3. **Database migrations** (e.g. Alembic or sqitch) instead of a single
   `schema.sql`, so the schema can change safely in production.
4. **Audit trail:** a `transfer_events` table recording every status change,
   who made it and why.
5. **Observability:** metrics (request rate, latency, pool usage), tracing,
   and alerts on old `PENDING` transfers (query a, run on a schedule). JSON
   logs with request ids are already in place.
6. **Idempotency key expiry:** like Revolut's 2-week window, plus storing a
   hash of the request so a reused key can be checked against the whole body.
7. **Rate limiting** at the API gateway or load balancer, per authenticated
   customer. An in-process limiter would be per-worker and would need a
   trusted client IP, so it belongs in front of the service.

## Project layout

```
app/
  main.py         app factory and routes
  middleware.py   request id, security headers, body cap, access log, safe 500
  service.py      business rules: create, get, cancel, list
  exceptions.py   business-rule failures (no HTTP)
  errors.py       maps failures to HTTP; one error format
  repository.py   all SQL, parameterised, typed rows
  models.py       request/response shapes and validation
  fees.py         fee and amount rules (Task 2)
  config.py, db.py, log.py, context.py
db/               schema.sql, seed.sql, 03-app-user.sh, queries.sql
tests/            unit, API, schema, privilege, query, concurrency and middleware tests
scripts/demo.sh   the presentation walkthrough
```
