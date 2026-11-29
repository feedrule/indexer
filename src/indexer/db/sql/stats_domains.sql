-- The registrable domain of the working feeds' URLs (a successful check in the last
-- success_days days), with how many feeds each has.
SELECT parent_domain, count(DISTINCT url) AS feeds
FROM health_checks
WHERE error IS NULL AND parent_domain IS NOT NULL
  AND checked_at > now() - make_interval(days => %(success_days)s)
GROUP BY parent_domain
