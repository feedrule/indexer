-- How many inputs each source (inputs.source: a list file's URL) has.
SELECT source, count(*) AS inputs FROM inputs GROUP BY source
