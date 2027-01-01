"""Which /static files change while the server runs (CODEBASE_AUDIT.md A10).

Background builders (the *_updater services) rewrite result, poll, candidate and party files in app/static/data while pages are open. Those must be revalidated
on every use (`Cache-Control: no-cache` -- the browser still sends If-None-Match, and an unchanged file answers 304 with no body), not served from the one-hour
cache that suits geometry, photos, scripts and styles. The rule is by file name so a new updater's output is covered by following the existing naming.
"""
from __future__ import annotations

import re

VOLATILE_DATA = re.compile(r"^/static/data/[^/]*(_results|_polls|_candidates|_parties|_balance|referendum|ballot_stats|datasheet|live)[^/]*\.json$")


ONE_HOUR = "public, max-age=3600"
FOREVER = "public, max-age=31536000, immutable"


def cache_control_for(path: str, asked_version: str | None = None, current_version: str | None = None) -> str | None:
    """The Cache-Control value for a /static path, or None when it is not static at all. An address that names the file's present version (`?v=` equal to it) can be
    kept for good: a changed file is asked for under a new address."""
    if not path.startswith("/static/"):
        return None
    if VOLATILE_DATA.match(path):
        return "no-cache"
    return FOREVER if asked_version and asked_version == current_version else ONE_HOUR
