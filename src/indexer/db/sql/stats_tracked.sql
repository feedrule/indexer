-- The tracked feed URLs (inputs), each in one state: working (a successful check in the last
-- success_days days), stopped (a success, but older), never_worked (checked, never a success;
-- cleanup keeps each URL's latest success, so none is lost) or unchecked; and how long ago each
-- was last checked, whatever the outcome. One row.
WITH ok AS (
    SELECT url, max(checked_at) AS last_ok
    FROM health_checks
    WHERE error IS NULL
    GROUP BY url
)
SELECT count(*) FILTER (WHERE ok.last_ok > now() - make_interval(days => %(success_days)s))
           AS working,
       count(*) FILTER (WHERE ok.last_ok <= now() - make_interval(days => %(success_days)s))
           AS stopped,
       count(*) FILTER (WHERE ok.url IS NULL AND i.last_checked_at IS NOT NULL) AS never_worked,
       count(*) FILTER (WHERE ok.url IS NULL AND i.last_checked_at IS NULL) AS unchecked,
       count(*) FILTER (WHERE i.last_checked_at > now() - interval '1 day') AS checked_day,
       count(*) FILTER (WHERE i.last_checked_at > now() - interval '7 days') AS checked_week,
       count(*) FILTER (WHERE i.last_checked_at > now() - interval '30 days') AS checked_month,
       count(*) FILTER (WHERE i.last_checked_at IS NULL) AS never_checked
FROM inputs i LEFT JOIN ok USING (url)
