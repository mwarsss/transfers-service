# Transfers service

A first version of a USD transfers service: customers send money to their
saved recipients. The fee is 3% of the amount, with a minimum of USD 2.00,
and the customer pays amount + fee. Amounts must be between USD 10 and
USD 1,000.

**Stack:** Python 3.14, FastAPI, PostgreSQL 17 (psycopg 3, plain SQL, no ORM),
pytest, mypy (strict), Docker Compose, GitHub Actions.

| Task | Where |
|---|---|
| 1. Database | [`db/schema.sql`](db/schema.sql), [`db/seed.sql`](db/seed.sql), [`db/queries.sql`](db/queries.sql) |
| 2. Fee fix | [`app/fees.py`](app/fees.py), [`tests/test_fees.py`](tests/test_fees.py) |
| 3. API + tests | [`app/`](app), [`tests/`](tests) |
| 4. Run anywhere | [`Dockerfile`](Dockerfile), [`docker-compose.yml`](docker-compose.yml), [`.env.example`](.env.example), [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| 5. Presentation | [`scripts/demo.sh`](scripts/demo.sh) |

Tasks 1 to 4 are complete. I left out a UI, authentication and pagination on
purpose (see [What I would do next](#what-i-would-do-next)).

## Where I focused

**Backend, data integrity and security.** A service that moves money has to
stay correct through bad input, client retries, simultaneous requests, a
database restart, and an attacker who finds a bug.

- **The database enforces the money rules itself**, through constraints, a
  composite foreign key and a lifecycle trigger ([Database](#database-task-1)).
- **Exact money:** `Decimal` and `NUMERIC(12,2)`, rounded half-up to the
  cent. Amounts travel as JSON strings, never floats.
- **No race conditions:** cancelling is one conditional `UPDATE`. A test fires
  ten parallel cancels, and exactly one succeeds.
- **Safe retries:** an optional `Idempotency-Key` header, following the IETF
  draft (the same idea as Revolut's `request_id` and Stripe's
  `Idempotency-Key`).
- **Least privilege:** the API's database account cannot delete, truncate or
  rewrite money ([Security](#security)).
- **Tests against a real PostgreSQL**, run under the API's own restricted
  account, because most of these guarantees live in the database.

## Quick start

You need Docker with Docker Compose.

```bash
cp .env.example .env          # local-only settings; .env is git-ignored
docker compose up --build     # PostgreSQL + schema + sample data + API
curl http://localhost:8000/health        # {"status":"ok"}
./scripts/demo.sh                        # the presentation walkthrough
```

Interactive API docs: <http://localhost:8000/docs>.

The schema and sample data load only when the database volume is first
created. To start again from a fresh database (also needed after editing
`.env`):

```bash
docker compose down -v && docker compose up --build
```

## Architecture

![Architecture](docs/diagrams/architecture.svg)

- **Each layer has one job.** Routes know HTTP but not SQL. The service knows
  the business rules but not HTTP: it raises `TransferNotCancellable`, and
  `errors.py` is the one place that turns it into a `409`. The repository
  holds all the SQL.
- **One database round trip per request.** Creating a transfer is a single
  `INSERT ... SELECT FROM recipients ... ON CONFLICT DO NOTHING`. It inserts
  only if the recipient belongs to the customer, and it can't create a
  duplicate for an idempotency key. Because it is one statement, there is no
  gap between checking and inserting.
- **Typed end to end.** Pydantic validates input, rows are frozen
  dataclasses, and `mypy --strict` passes without any `type: ignore`.

## Database (Task 1)

![Database schema](docs/diagrams/schema.svg)

![Transfer status lifecycle](docs/diagrams/lifecycle.svg)

- [`db/schema.sql`](db/schema.sql): tables, constraints, indexes, the
  lifecycle trigger and the grants.
- [`db/seed.sql`](db/seed.sql): 4 customers, 6 recipients and 12 transfers,
  covering all four statuses. Dates are relative to the moment the seed runs,
  so the "this month" query always has data.
- [`db/queries.sql`](db/queries.sql):
  - (a) `PENDING` transfers older than 1 hour
  - (b) totals per customer this month
  - (c) customers who have never sent a transfer

  [`tests/test_queries.py`](tests/test_queries.py) checks each query's result
  against the seed data.

To run the queries on the running stack:

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /queries/queries.sql'
```

## The fee bug (Task 2)

The original function had five bugs:

1. `amount * 0.3` charged 30%, not 3%.
2. `fee == 2` compared instead of assigning, so the minimum fee never applied.
3. `round(fee)` rounded to whole dollars.
4. Float arithmetic made `117.50 * 0.03` come out as `3.52499999...`, so it
   rounded to 3.52 instead of 3.53. Python's `round` also rounds halves to
   even, which is not how money is rounded.
5. Amounts outside 10 to 1,000 were accepted.

The fix uses `Decimal`, rounds `ROUND_HALF_UP` to the cent, then applies
`max(fee, 2.00)`. [`tests/test_fees.py`](tests/test_fees.py) covers the five
cases from the brief, and also checks all 99,001 valid amounts against a
separate formula that works in whole cents.

## API (Task 3)

| Method and path | Success | Errors |
|---|---|---|
| `GET /health` | `200 {"status":"ok"}` | `503` database unreachable |
| `POST /transfers` | `201` + transfer, `Location` header | `400` invalid input, unknown customer, or recipient not theirs; `422` idempotency key reused for a different transfer |
| `GET /transfers/{id}` | `200` + transfer | `404` not found, `400` invalid id |
| `PATCH /transfers/{id}/cancel` | `200` + cancelled transfer | `409` not `PENDING`, `404` not found |
| `GET /customers/{id}/transfers?status=` | `200 {"customerId", "count", "transfers": [...]}`, newest first | `404` unknown customer, `400` invalid status |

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

Every error has the same shape. `code` is stable, for programs; `message` is
for people; and `requestId` matches the `X-Request-ID` response header and the
server logs:

```json
{"error":{"code":"VALIDATION_ERROR","message":"Invalid request. amount: must be between 10.00 and 1000.00 USD",
 "details":[{"field":"amount","message":"must be between 10.00 and 1000.00 USD"}],
 "requestId":"3f0c9a1e5b7d4c2a8e6f1b0d9c8a7e6f"}}
```

## Tests

```bash
docker compose run --rm --build tests    # in Docker; --build so it never tests a stale image
```

Locally, with [uv](https://docs.astral.sh/uv/) and any PostgreSQL server:

```bash
uv sync
uv run pytest tests/test_fees.py         # unit tests, no database needed
DB_HOST=localhost DB_PORT=5432 DB_NAME=transfers DB_USER=<owner> DB_PASSWORD=... uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

The tests connect as the database owner. They build their own database,
`<DB_NAME>_test`, on every run, so the data the API serves is never touched.
The API itself runs as a throwaway login in its restricted role, so a missing
grant fails a test, not production.

On every push, CI ([`ci.yml`](.github/workflows/ci.yml)) runs:

1. ruff, `mypy --strict`, and zizmor (a security linter for the workflow)
2. the full test suite against PostgreSQL
3. `pip-audit` on the locked dependencies
4. the Compose stack, started exactly as in [Quick start](#quick-start), then
   smoke-tested over HTTP, with the SQL queries and the containerised tests

## Security

![Database roles and grants](docs/diagrams/roles.svg)

| Layer | Control |
|---|---|
| Database | The API's account can `SELECT` and `INSERT`, and can `UPDATE` only `(status, updated_at)` on transfers. It has no DELETE, TRUNCATE or DDL rights and does not own the tables. A test proves each refusal. |
| Database | A trigger allows only one change after creation: the status, and only out of `PENDING`. CHECK constraints and the composite foreign key hold even for SQL run by hand. |
| Database | API connections have a `statement_timeout` (5 s) and an `idle_in_transaction_session_timeout` (10 s). |
| Queries | Every value is a bound parameter. User input is never formatted into SQL. |
| Input | Strict validation: no type coercion for ids, no unknown fields, plain-decimal money only, ids within `BIGINT`. Invalid input gets a `400` before any database work. |
| HTTP | `no-store`, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, CORP, and a deny-all CSP. A 16 KiB body cap (`413`) applies to both the declared and the streamed size. |
| HTTP | A client-supplied `X-Request-ID` is kept only if it is short and alphanumeric, so it can't inject log lines. `500` responses never include internals. |
| Container | Non-root user, read-only filesystem, all Linux capabilities dropped, `no-new-privileges`. The database port is not published. |
| Secrets | No real secrets are committed. Compose refuses to start without a `.env`, and the password is left out of the settings `repr`. |
| Supply chain | Locked dependencies (`uv.lock`), images pinned by digest, and actions pinned by commit SHA, because a tag can be repointed: in March 2026 attackers force-pushed 76 of 77 `trivy-action` tags to malicious code (CVE-2026-33634). `pip-audit` runs in CI. Dependabot is configured but paused until this submission has been reviewed. |
## Performance

Requests per second, measured with [oha](https://github.com/hatoo/oha) on a
12-core laptop, 32 concurrent connections:

| Change | `GET /transfers/{id}` | `POST /transfers` |
|---|---|---|
| First version | 782 | 355 |
| One-statement create (was 5 round trips) | | 644 |
| + hardening middleware | ~700 | ~610 |
| + uvloop and httptools | ~800 | ~680 |
| 2 workers (default, `WEB_CONCURRENCY=2`) | ~1,300 | ~1,050 |
| 4 workers | ~2,040 | ~1,400 |

One trade-off is deliberate. The pool tests each connection before handing it
out, which costs about 20% of single-worker throughput. Without that check,
about 10 requests fail with `503` after every database restart. For money,
availability matters more, and extra workers win back far more than the check
costs.

## Assumptions

- **Fee:** 3%, rounded half-up to the cent, then the USD 2.00 minimum. The 10
  and 1,000 limits are inclusive. Amounts with fractions of a cent are
  rejected, not rounded.
- **"This month"** (query b) is the calendar month in Harare time (UTC+2).
  Only `PENDING` and `PAID` transfers count; `FAILED` and `CANCELLED` moved no
  money.
- **"Never sent a transfer"** (query c) means no transfer of any status.
- **Unknown customer, or a recipient the customer doesn't own,** on
  `POST /transfers` gets a `400`, as the brief specifies for invalid input. An
  unknown customer on `GET /customers/{id}/transfers` gets a `404`.
- **No authentication.** The brief defines none, so `customerId` comes from
  the request body. In production it would come from the authenticated
  session.
- **Idempotent replays** return `200` with `Idempotent-Replayed: true`, so the
  client can tell that nothing new was created. Keys are scoped per customer.
- **`PAID` and `FAILED`** would be set by the payment processor and are out of
  scope here. The trigger already allows only those transitions.

## What I would do next

1. **Authentication and authorisation:** take the customer from a token, and
   stop customers reading each other's transfers. Today, ids are sequential
   and guessable.
2. **Pagination** of `GET /customers/{id}/transfers`, keyset-based on
   `(created_at, id)`. The response is already an object, so adding it won't
   break clients.
3. **Migrations** (Alembic or sqitch) instead of a single `schema.sql`.
4. **Audit trail:** a `transfer_events` table recording every status change,
   who made it and why.
5. **Observability:** metrics, tracing, and alerts on stale `PENDING`
   transfers (query a, run on a schedule).
6. **Idempotency key expiry** (Revolut uses two weeks), plus storing a hash of
   each request so a reused key can be checked against the whole body.
7. **Rate limiting** per customer at the gateway. An in-process limiter would
   count each worker separately.

## Project layout

```
app/       main (routes), middleware, service, exceptions, errors, repository,
           models, fees, config, db, log, context
db/        schema.sql, seed.sql, queries.sql, 03-app-user.sh
docs/      diagrams (SVG)
tests/     fees, API, schema, privileges, queries, concurrency, middleware,
           errors, database outage
scripts/   demo.sh
```
