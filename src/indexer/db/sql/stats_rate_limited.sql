-- The rate-limited checks of the last 7 days (429, or 503 with Retry-After) by the registrable
-- domain of their URL: how many checks, and how many distinct feeds.
SELECT parent_domain, count(*) AS checks, count(DISTINCT url) AS feeds
FROM health_checks
WHERE error = 'rate_limited' AND checked_at > now() - interval '7 days'
GROUP BY parent_domain
