-- The distinct domains of the working feeds' URLs (a successful check in the last success_days
-- days): parent_domain, where a private suffix counts (alice.github.io is its own domain).
SELECT DISTINCT parent_domain
FROM health_checks
WHERE error IS NULL AND parent_domain IS NOT NULL
  AND checked_at > now() - make_interval(days => %(success_days)s)
