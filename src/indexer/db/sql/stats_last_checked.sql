-- The tracked feed URLs (inputs) by how long ago they were last checked, whatever the outcome.
-- One row; the buckets are cumulative except older and never.
SELECT count(*) FILTER (WHERE last_checked_at > now() - interval '1 day') AS checked_day,
       count(*) FILTER (WHERE last_checked_at > now() - interval '7 days') AS checked_week,
       count(*) FILTER (WHERE last_checked_at > now() - interval '30 days') AS checked_month,
       count(*) FILTER (WHERE last_checked_at <= now() - interval '30 days') AS checked_older,
       count(*) FILTER (WHERE last_checked_at IS NULL) AS never_checked
FROM inputs
