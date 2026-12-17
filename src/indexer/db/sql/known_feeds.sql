-- Every input, and whether it works as far as we know: false once it was checked without its feed
-- ever parsing (a parsed feed has a row in feeds), true if it was never checked.
SELECT i.url, i.last_checked_at IS NULL OR f.url IS NOT NULL AS works
FROM inputs i LEFT JOIN feeds f USING (url)
ORDER BY i.first_seen_at, i.url
