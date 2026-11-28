-- One-time: the proposal feeds (inputs.source under data/proposals, or data/survivors before the
-- rename) first seen more than `hours` hours ago are marked never checked, so the next check
-- runs pick them first. Their health checks stay (they stay published meanwhile).
UPDATE inputs SET last_checked_at = NULL
WHERE (source LIKE '%%/data/proposals%%' OR source LIKE '%%/data/survivors%%')
  AND first_seen_at < now() - make_interval(hours => %(hours)s)
