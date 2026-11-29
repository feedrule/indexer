-- The checks of the last 7 days by outcome (error null: success), with how many of them were
-- in the last day.
SELECT error, count(*) AS week,
       count(*) FILTER (WHERE checked_at > now() - interval '1 day') AS day
FROM health_checks
WHERE checked_at > now() - interval '7 days'
GROUP BY error
