-- One-time: the proposal feeds (inputs.source under data/proposals, or data/survivors before the
-- rename) first seen more than `hours` hours ago lose every health check and are marked never
-- checked, so the next check runs pick them first. feeds and inputs rows stay.
WITH targets AS (
    SELECT url FROM inputs
    WHERE (source LIKE '%%/data/proposals%%' OR source LIKE '%%/data/survivors%%')
      AND first_seen_at < now() - make_interval(hours => %(hours)s)
), deleted AS (
    DELETE FROM health_checks h USING targets t WHERE h.url = t.url RETURNING h.url
), marked AS (
    UPDATE inputs i SET last_checked_at = NULL FROM targets t WHERE i.url = t.url RETURNING i.url
)
SELECT (SELECT count(*) FROM marked), (SELECT count(*) FROM deleted)
