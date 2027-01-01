"""How the indexer fetches: feedrule-rss-client's guarded fetcher, under our name. Every fetch
takes its settings from `fetch_config`, never from FetchConfig, whose User-Agent is not ours."""

import functools

from feedrule_rss_client import FetchConfig

from indexer import __version__

TOKEN = "Feedrule-Indexer"  # the name a site's robots.txt knows us by
# Names the project and links to it, so a site's operator can see who polls and how to reach us.
USER_AGENT = f"{TOKEN}/{__version__} (+https://github.com/feedrule/indexer)"

fetch_config = functools.partial(FetchConfig, user_agent=USER_AGENT)
