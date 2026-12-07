-- Sample data. All people are fictional, and emails use example.com.
--
-- Transfer dates are relative to the moment the seed runs, not hard-coded,
-- so queries.sql returns meaningful rows whenever the database is created:
--   * "now"         rows are minutes or hours old (this month)
--   * "month_start" rows are dated before the start of the current month
--                   (Harare time), so they always count as earlier months.
-- Fees are 3% rounded half-up to the cent, with a USD 2.00 minimum, and
-- total = amount + fee (the schema's CHECK constraints reject anything else).

BEGIN;

INSERT INTO customers (full_name, email) VALUES
    ('Tendai Moyo',     'tendai.moyo@example.com'),
    ('Rudo Chikwanha',  'rudo.chikwanha@example.com'),
    ('Farai Ndlovu',    'farai.ndlovu@example.com'),
    ('Nyasha Dube',     'nyasha.dube@example.com');   -- never sends a transfer

INSERT INTO recipients (customer_id, full_name)
SELECT c.id, v.recipient_name
FROM (VALUES
    ('tendai.moyo@example.com',    'Chipo Moyo'),
    ('tendai.moyo@example.com',    'Tatenda Moyo'),
    ('rudo.chikwanha@example.com', 'Kudzai Chikwanha'),
    ('rudo.chikwanha@example.com', 'Blessing Mutasa'),
    ('farai.ndlovu@example.com',   'Tsitsi Ndlovu'),
    ('nyasha.dube@example.com',    'Gift Dube')
) AS v(customer_email, recipient_name)
JOIN customers c ON c.email = v.customer_email;

WITH clock AS (
    SELECT now() AS now,
           date_trunc('month', now() AT TIME ZONE 'Africa/Harare')
               AT TIME ZONE 'Africa/Harare' AS month_start
)
INSERT INTO transfers (customer_id, recipient_id, amount, fee, total, status, created_at, updated_at)
SELECT r.customer_id,
       r.id,
       v.amount,
       v.fee,
       v.total,
       v.status,
       t.created_at,
       t.created_at + v.settled_after
FROM (VALUES
    -- recipient           amount    fee    total    status       anchor         age                  settled after
    ('Chipo Moyo',        100.00,  3.00,  103.00, 'PENDING',   'now',         interval '3 hours',   interval '0'),
    ('Tatenda Moyo',       50.00,  2.00,   52.00, 'PENDING',   'now',         interval '20 minutes',interval '0'),
    ('Chipo Moyo',        250.00,  7.50,  257.50, 'PAID',      'now',         interval '5 hours',   interval '5 minutes'),
    ('Tatenda Moyo',     1000.00, 30.00, 1030.00, 'PAID',      'month_start', interval '3 days',    interval '5 minutes'),
    ('Chipo Moyo',         66.67,  2.00,   68.67, 'CANCELLED', 'now',         interval '4 hours',   interval '15 minutes'),
    ('Kudzai Chikwanha',  500.00, 15.00,  515.00, 'PAID',      'now',         interval '2 hours',   interval '5 minutes'),
    ('Blessing Mutasa',   117.50,  3.53,  121.03, 'PENDING',   'now',         interval '6 hours',   interval '0'),
    ('Kudzai Chikwanha',   10.00,  2.00,   12.00, 'FAILED',    'now',         interval '90 minutes',interval '2 minutes'),
    ('Blessing Mutasa',   300.00,  9.00,  309.00, 'PAID',      'month_start', interval '10 days',   interval '5 minutes'),
    ('Tsitsi Ndlovu',      75.00,  2.25,   77.25, 'PAID',      'now',         interval '45 minutes',interval '5 minutes'),
    ('Tsitsi Ndlovu',     200.00,  6.00,  206.00, 'PENDING',   'now',         interval '30 minutes',interval '0'),
    ('Tsitsi Ndlovu',      40.00,  2.00,   42.00, 'CANCELLED', 'month_start', interval '40 days',   interval '1 hour')
) AS v(recipient_name, amount, fee, total, status, anchor, age, settled_after)
JOIN recipients r ON r.full_name = v.recipient_name
CROSS JOIN clock
CROSS JOIN LATERAL (
    SELECT CASE v.anchor WHEN 'now' THEN clock.now ELSE clock.month_start END - v.age AS created_at
) AS t
ORDER BY t.created_at;   -- ids increase with time, like real traffic

COMMIT;
