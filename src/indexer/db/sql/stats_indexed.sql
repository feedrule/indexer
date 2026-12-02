-- The oldest and newest of the listed feeds' latest successful checks (listed as in
-- listed_feeds.sql). One row; nulls with no listed feed.
WITH latest_ok AS (
    SELECT DISTINCT ON (url) url, checked_at, last_item_date
    FROM health_checks
    WHERE error IS NULL AND checked_at > now() - make_interval(days => %(success_days)s)
    ORDER BY url, checked_at DESC
)
SELECT min(l.checked_at) AS oldest, max(l.checked_at) AS newest
FROM latest_ok l JOIN feeds f USING (url)
WHERE l.last_item_date > now() - make_interval(years => %(item_years)s)
