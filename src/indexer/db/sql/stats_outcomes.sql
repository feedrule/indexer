-- The checks of the last 7 days by outcome, with how many of them were in the last day: the
-- error, or for a success 'not_modified' (a 304 to a conditional fetch: nothing parsed) or
-- null (fetched and parsed).
SELECT CASE WHEN error IS NOT NULL THEN error WHEN http_status = 304 THEN 'not_modified' END
           AS outcome,
       count(*) AS week,
       count(*) FILTER (WHERE checked_at > now() - interval '1 day') AS day
FROM health_checks
WHERE checked_at > now() - interval '7 days'
GROUP BY 1
