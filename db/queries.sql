-- Reporting queries. Run against the compose database with:
--   docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /queries/queries.sql'
--
-- Each query starts with a "-- name:" line; the test suite uses these
-- markers to run each query against the seed data and check its result.


-- name: pending_older_than_1_hour
-- (a) PENDING transfers older than 1 hour, with customer and recipient names.
--     Oldest first: those are the ones most overdue for attention.
--     Uses the partial index transfers_pending_created_idx.
SELECT t.id                                  AS transfer_id,
       c.full_name                           AS customer_name,
       r.full_name                           AS recipient_name,
       t.amount,
       t.fee,
       t.total,
       t.created_at,
       date_trunc('second', now() - t.created_at) AS pending_for
FROM transfers t
JOIN customers  c ON c.id = t.customer_id
JOIN recipients r ON r.id = t.recipient_id
WHERE t.status = 'PENDING'
  AND t.created_at < now() - interval '1 hour'
ORDER BY t.created_at, t.id;


-- name: monthly_totals_per_customer
-- (b) Total amount and total fees per customer for the current calendar
--     month, highest total amount first.
--     * "This month" is the calendar month in Harare time (Africa/Harare,
--       UTC+2), so transfers made just after local midnight on the 1st are
--       not counted in the previous month, as they would be with a UTC month.
--     * Only PENDING and PAID count. FAILED and CANCELLED transfers moved no
--       money and earned no fee. To count every status, delete the
--       "AND t.status IN" line.
--     * Customers with no counted transfers this month are not listed.
SELECT c.id                AS customer_id,
       c.full_name         AS customer_name,
       count(*)            AS transfer_count,
       sum(t.amount)       AS total_amount,
       sum(t.fee)          AS total_fees,
       sum(t.total)        AS total_charged
FROM transfers t
JOIN customers c ON c.id = t.customer_id
WHERE t.created_at >= date_trunc('month', now() AT TIME ZONE 'Africa/Harare')
                          AT TIME ZONE 'Africa/Harare'
  AND t.status IN ('PENDING', 'PAID')
GROUP BY c.id, c.full_name
ORDER BY total_amount DESC, c.id;


-- name: customers_without_transfers
-- (c) Customers who have never sent a transfer, of any status.
--     NOT EXISTS (an anti-join) instead of NOT IN: NOT IN returns no rows at
--     all if the subquery ever yields a NULL, and NOT EXISTS has no such trap.
SELECT c.id,
       c.full_name,
       c.email,
       c.created_at
FROM customers c
WHERE NOT EXISTS (
    SELECT 1 FROM transfers t WHERE t.customer_id = c.id
)
ORDER BY c.id;
