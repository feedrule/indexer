# Security model

Every URL is untrusted. They are fetched with
[feedrule-rss-client](https://github.com/feedrule/rss-client), our library, which has the fetching
rules, the feed parser and their tests. indexer:

- accepts only `http`/`https`, rejects credentials in the URL, and allows ports 80 and 443 only;
- connects only to public IP addresses. Private, loopback, link-local (including
  169.254.169.254), Azure's platform address 168.63.129.16 (reachable from GitHub-hosted
  runners), CGNAT, multicast, reserved, documentation, ULA and similar ranges are blocked,
  including their IPv4-mapped, NAT64 and 6to4 forms (the library's `ippolicy.py`);
- is safe against DNS rebinding: the address check runs inside aiohttp's connector, on the exact
  addresses the socket then connects to (`GuardedResolver`, DNS cache off), and again in the
  socket factory right before each socket is created. There is no second lookup;
- follows at most 3 redirects by hand, re-applying every rule to each hop;
- enforces a 7 s deadline per fetch (redirects and body included), a 3 s connect timeout, a
  5 MB body limit counted after decompression (gzip bombs stop at the limit), header size/count
  limits, GET only, no cookies, and ignores proxy environment variables;
- parses XML with defusedxml (no entity expansion, no external references, DTDs never loaded)
  and ignores `Content-Type`;
- runs 20 fetches at once by default (50 in check.yml), at most 2 per host; a failure never stops the run.

Lists and Common Crawl files are downloaded through the same fetcher (with larger size limits).
Text from feeds is escaped wherever it is published. The User-Agent is
`Feedrule-Indexer/<version> (+https://github.com/feedrule/indexer)`: it names the project and links
to it, so a site's operator can see who is polling and how to reach us.
