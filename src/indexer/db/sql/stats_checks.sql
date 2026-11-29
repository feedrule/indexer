-- Statistics over the working feeds: each URL's latest successful check in the last
-- success_days days, with its metadata in feeds. One row; percentiles are null with no rows.
-- Redirects count only the feeds not from Common Crawl (crawl_license): those are stored under
-- the URL they redirect to, so they never redirect. No response times: until 2026-11-30 they
-- included the checker's own queueing (DNS behind CPU work), so they are not published.
WITH latest_ok AS (
    SELECT DISTINCT ON (url) url, file_size, item_count, ttl, etag,
           last_modified, redirected, first_redirect_status
    FROM health_checks
    WHERE error IS NULL AND checked_at > now() - make_interval(days => %(success_days)s)
    ORDER BY url, checked_at DESC
)
SELECT count(*) AS working,
       count(*) FILTER (WHERE etag IS NOT NULL) AS etag,
       count(*) FILTER (WHERE last_modified IS NOT NULL) AS last_modified,
       count(*) FILTER (WHERE etag IS NOT NULL AND last_modified IS NOT NULL) AS both_validators,
       count(*) FILTER (WHERE etag IS NULL AND last_modified IS NULL) AS no_validator,
       count(*) FILTER (WHERE ttl IS NOT NULL) AS ttl,
       count(*) FILTER (WHERE NOT crawled) AS not_crawled,
       count(*) FILTER (WHERE redirected AND NOT crawled) AS redirected,
       count(*) FILTER (WHERE first_redirect_status IN (301, 308) AND NOT crawled)
           AS permanent_redirects,
       count(*) FILTER (WHERE first_redirect_status IN (302, 303, 307) AND NOT crawled)
           AS temporary_redirects,
       percentile_disc(0.1) WITHIN GROUP (ORDER BY file_size) AS bytes_p10,
       percentile_disc(0.25) WITHIN GROUP (ORDER BY file_size) AS bytes_p25,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY file_size) AS bytes_p50,
       percentile_disc(0.75) WITHIN GROUP (ORDER BY file_size) AS bytes_p75,
       percentile_disc(0.9) WITHIN GROUP (ORDER BY file_size) AS bytes_p90,
       percentile_disc(0.99) WITHIN GROUP (ORDER BY file_size) AS bytes_p99,
       max(file_size) AS bytes_max,
       percentile_disc(0.1) WITHIN GROUP (ORDER BY item_count) AS items_p10,
       percentile_disc(0.25) WITHIN GROUP (ORDER BY item_count) AS items_p25,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY item_count) AS items_p50,
       percentile_disc(0.75) WITHIN GROUP (ORDER BY item_count) AS items_p75,
       percentile_disc(0.9) WITHIN GROUP (ORDER BY item_count) AS items_p90,
       percentile_disc(0.99) WITHIN GROUP (ORDER BY item_count) AS items_p99,
       max(item_count) AS items_max,
       count(*) FILTER (WHERE f.icon IS NOT NULL OR f.logo IS NOT NULL) AS image,
       count(*) FILTER (WHERE f.rights IS NOT NULL OR f.license IS NOT NULL) AS rights,
       count(*) FILTER (WHERE f.self_url IS NOT NULL) AS self_link,
       count(*) FILTER (WHERE f.new_feed_url IS NOT NULL) AS new_feed_url
FROM (
    SELECT l.*, coalesce(i.source_license = %(crawl_license)s, false) AS crawled
    FROM latest_ok l LEFT JOIN inputs i USING (url)
) l
LEFT JOIN feeds f USING (url)
