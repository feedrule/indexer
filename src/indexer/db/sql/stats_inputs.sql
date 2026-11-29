-- The inputs by the month they were first seen (YYYY-MM, UTC) and their source.
SELECT to_char(date_trunc('month', first_seen_at AT TIME ZONE 'UTC'), 'YYYY-MM') AS month,
       source, count(*) AS inputs
FROM inputs
GROUP BY 1, 2
