-- For a conditional fetch: the latest successful check of each of these URLs whose feed was
-- parsed in the last refresh_days days (so every feed is parsed again at least that often,
-- whatever its server answers), with its validators and its content, which a 304 carries over.
SELECT DISTINCT ON (h.url) h.url, h.etag, h.last_modified, h.last_item_date, h.item_count,
       h.file_size, h.ttl, h.oldest_item_date, h.recent_posts
FROM health_checks h JOIN feeds f USING (url)
WHERE h.url = ANY(%(urls)s) AND h.error IS NULL
  AND f.parsed_at > now() - make_interval(days => %(refresh_days)s)
  AND (h.etag IS NOT NULL OR h.last_modified IS NOT NULL)
ORDER BY h.url, h.checked_at DESC, h.id DESC
