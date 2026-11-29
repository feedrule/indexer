-- The generator the working feeds declare (feeds with a successful check in the last
-- success_days days), with how many declare it, exactly as written.
SELECT f.generator, count(*) AS feeds
FROM feeds f
WHERE f.generator IS NOT NULL
  AND EXISTS (
      SELECT 1 FROM health_checks h
      WHERE h.url = f.url AND h.error IS NULL
        AND h.checked_at > now() - make_interval(days => %(success_days)s)
  )
GROUP BY f.generator
