-- Transfers service schema (PostgreSQL 17)
--
-- Design rules:
--   * Money is NUMERIC(12,2): exact decimal cents, never floating point.
--   * Every timestamp is TIMESTAMPTZ (an absolute instant, stored in UTC).
--   * The database enforces the business rules it can, so a bug in the API
--     (or a manual SQL fix) cannot store a transfer that breaks them.

BEGIN;

CREATE TABLE customers (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name   TEXT        NOT NULL CHECK (length(btrim(full_name)) BETWEEN 1 AND 200),
    email       TEXT        NOT NULL CHECK (email LIKE '%_@_%'),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One account per email address, ignoring case.
CREATE UNIQUE INDEX customers_email_key ON customers (lower(email));


CREATE TABLE recipients (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id  BIGINT      NOT NULL REFERENCES customers (id) ON DELETE RESTRICT,
    full_name    TEXT        NOT NULL CHECK (length(btrim(full_name)) BETWEEN 1 AND 200),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Redundant as a key (id is already unique), but it lets transfers
    -- reference the pair (recipient, owner) with a composite foreign key.
    CONSTRAINT recipients_id_customer_key UNIQUE (id, customer_id)
);

CREATE INDEX recipients_customer_id_idx ON recipients (customer_id);


CREATE TABLE transfers (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id      BIGINT        NOT NULL REFERENCES customers (id) ON DELETE RESTRICT,
    recipient_id     BIGINT        NOT NULL,
    amount           NUMERIC(12,2) NOT NULL,
    fee              NUMERIC(12,2) NOT NULL,
    total            NUMERIC(12,2) NOT NULL,
    status           TEXT          NOT NULL DEFAULT 'PENDING',
    idempotency_key  TEXT,
    created_at       TIMESTAMPTZ   NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ   NOT NULL DEFAULT now(),

    CONSTRAINT transfers_status_check
        CHECK (status IN ('PENDING', 'PAID', 'FAILED', 'CANCELLED')),
    CONSTRAINT transfers_amount_range_check
        CHECK (amount BETWEEN 10.00 AND 1000.00),
    CONSTRAINT transfers_fee_minimum_check
        CHECK (fee >= 2.00),
    CONSTRAINT transfers_total_check
        CHECK (total = amount + fee),
    CONSTRAINT transfers_updated_after_created_check
        CHECK (updated_at >= created_at),
    CONSTRAINT transfers_idempotency_key_length_check
        CHECK (length(idempotency_key) BETWEEN 1 AND 255),

    -- "The recipient belongs to that customer" is enforced here, not only in
    -- the API: the (recipient, customer) pair must exist in recipients.
    CONSTRAINT transfers_recipient_owner_fkey
        FOREIGN KEY (recipient_id, customer_id)
        REFERENCES recipients (id, customer_id) ON DELETE RESTRICT,

    -- A retried POST with the same Idempotency-Key cannot create a second
    -- transfer. Keys are scoped per customer. NULLs never conflict, so
    -- requests without a key are unaffected.
    CONSTRAINT transfers_customer_idempotency_key UNIQUE (customer_id, idempotency_key)
);

-- GET /customers/{id}/transfers: newest first, optional status filter.
CREATE INDEX transfers_customer_created_idx
    ON transfers (customer_id, created_at DESC, id DESC);

-- Supports the composite foreign key when a recipient is deleted.
CREATE INDEX transfers_recipient_idx ON transfers (recipient_id);

-- "PENDING transfers older than 1 hour" scans only pending rows, which stay a
-- small fraction of the table as transfers settle.
CREATE INDEX transfers_pending_created_idx
    ON transfers (created_at) WHERE status = 'PENDING';


-- Lifecycle guard. Once a transfer leaves PENDING its status is final, and
-- the money columns and parties never change after creation. This stops an
-- accidental UPDATE (for example from a bad manual fix) from rewriting money
-- history.
CREATE FUNCTION transfers_guard_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.customer_id  IS DISTINCT FROM OLD.customer_id
       OR NEW.recipient_id IS DISTINCT FROM OLD.recipient_id
       OR NEW.amount       IS DISTINCT FROM OLD.amount
       OR NEW.fee          IS DISTINCT FROM OLD.fee
       OR NEW.total        IS DISTINCT FROM OLD.total
       OR NEW.created_at   IS DISTINCT FROM OLD.created_at
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key THEN
        RAISE EXCEPTION 'transfer % is immutable except for its status', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;

    IF NEW.status IS DISTINCT FROM OLD.status AND OLD.status <> 'PENDING' THEN
        RAISE EXCEPTION 'transfer % is % and cannot change status', OLD.id, OLD.status
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;

    RETURN NEW;
END;
$$;

CREATE TRIGGER transfers_guard_update
    BEFORE UPDATE ON transfers
    FOR EACH ROW EXECUTE FUNCTION transfers_guard_update();


-- Least privilege. The API never connects as the owner/superuser: it logs in
-- as a user in the transfers_app group (created by 03-app-user.sh), which can
-- only do what the API needs:
--   * read customers and recipients
--   * read and create transfers
--   * change a transfer's status and updated_at, and nothing else
-- No DELETE, no TRUNCATE, no DDL. If the API were ever compromised (for
-- example through SQL injection), it still could not erase or rewrite money
-- history, or alter the schema.
DO $$
BEGIN
    -- Roles are cluster-wide, so another database may already have created it.
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'transfers_app') THEN
        CREATE ROLE transfers_app NOLOGIN;
    END IF;
END;
$$;

GRANT USAGE ON SCHEMA public TO transfers_app;
GRANT SELECT ON customers, recipients TO transfers_app;
GRANT SELECT, INSERT ON transfers TO transfers_app;
GRANT UPDATE (status, updated_at) ON transfers TO transfers_app;

COMMIT;
