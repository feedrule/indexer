-- The oldest and newest of the listed feeds' latest checks, whatever their outcome (listed as in
-- listed_feeds.sql, last_checked_at as there). One row; nulls with no listed feed.
WITH latest_ok AS (
    SELECT DISTINCT ON (url) url, checked_at, last_item_date
    FROM health_checks
    WHERE error IS NULL AND checked_at > now() - make_interval(days => %(success_days)s)
    ORDER BY url, checked_at DESC
)
SELECT min(coalesce(i.last_checked_at, l.checked_at)) AS oldest,
       max(coalesce(i.last_checked_at, l.checked_at)) AS newest
FROM latest_ok l JOIN feeds f USING (url) LEFT JOIN inputs i USING (url)
WHERE l.last_item_date > now() - make_interval(years => %(item_years)s)
