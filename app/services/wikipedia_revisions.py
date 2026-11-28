"""Cheap "has this Wikipedia page changed?" checks, so the polling collector can look at many pages often without downloading them (improvements.txt, worldwide poll collection reform, 4-5).

One MediaWiki query (action=query&prop=revisions) answers for up to 50 titles at once with each page's latest revision id and timestamp; the full wikitext is only fetched, once, for a page whose
revision moved. This follows the API's etiquette (https://www.mediawiki.org/wiki/API:Etiquette): requests are serialised through one lock with a minimum spacing, carry an informative
User-Agent, send `maxlag`, and honour `Retry-After` (seconds or an HTTP date) and maxlag errors with bounded, jittered backoff. A redirect is followed and the answer is reported under the
title that was asked for. Nothing here parses poll data or touches the database.
"""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Iterable

import requests

API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "TheElectionTerminal/1.0 (public election map; polling revision checks; https://github.com/ - contact via the repository owner)"
BATCH = 50
MAXLAG = 5
MIN_SPACING_SECONDS = 1.0
MAX_ATTEMPTS = 4
CONNECT_TIMEOUT, READ_TIMEOUT = 5, 20
BACKOFF_CAP_SECONDS = 60.0

_LOCK = threading.Lock()
_last_request_at = 0.0


class RevisionCheckError(RuntimeError):
    """A revision check that could not be completed (network, HTTP error, malformed answer). It is a failed CHECK, never evidence that a page is unchanged or withdrawn."""


@dataclass(frozen=True)
class Revision:
    title: str                       # the title that was asked for
    page_id: int | None
    revid: int | None                # None for a missing page
    timestamp: str | None            # the edit time Wikipedia reports (not the original poll's publication time)
    missing: bool = False


def retry_after_seconds(value: str | None, *, now: datetime | None = None) -> float | None:
    """Seconds to wait from a Retry-After header: delta-seconds or an HTTP date; None when absent or unreadable."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - (now or datetime.now(timezone.utc))).total_seconds())


def _backoff(attempt: int, hint: float | None) -> float:
    base = hint if hint is not None else min(BACKOFF_CAP_SECONDS, 2.0 ** attempt)
    return min(BACKOFF_CAP_SECONDS, base) + random.uniform(0, 0.5)


def _get(params: dict, *, get: Callable = requests.get, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> dict:
    global _last_request_at
    last_error: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        with _LOCK:
            wait = _last_request_at + MIN_SPACING_SECONDS - clock()
            if wait > 0:
                sleep(wait)
            _last_request_at = clock()
            try:
                response = get(API, params={**params, "maxlag": MAXLAG, "format": "json", "formatversion": 2}, headers={"User-Agent": USER_AGENT}, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
            except requests.RequestException as exc:
                last_error, hint = exc, None
            else:
                hint = retry_after_seconds(response.headers.get("Retry-After"))
                if response.status_code in (429, 503):
                    last_error = RevisionCheckError(f"HTTP {response.status_code}")
                elif response.status_code >= 400:
                    raise RevisionCheckError(f"HTTP {response.status_code}")
                else:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise RevisionCheckError("the revision answer was not JSON") from exc
                    error = data.get("error")
                    if error and error.get("code") == "maxlag":
                        last_error, hint = RevisionCheckError("the wiki's databases are lagging (maxlag)"), hint or 5.0
                    elif error:
                        raise RevisionCheckError(f"MediaWiki error {error.get('code')}")
                    else:
                        return data
        if attempt < MAX_ATTEMPTS - 1:
            sleep(_backoff(attempt, hint))
    raise RevisionCheckError(f"revision check failed after {MAX_ATTEMPTS} attempts: {last_error}")


def check_revisions(titles: Iterable[str], **kwargs) -> dict[str, Revision]:
    """{asked title: Revision} for every title, batched 50 to a request."""
    wanted = list(dict.fromkeys(titles))
    out: dict[str, Revision] = {}
    for start in range(0, len(wanted), BATCH):
        chunk = wanted[start:start + BATCH]
        data = _get({"action": "query", "prop": "revisions", "rvprop": "ids|timestamp", "rvslots": "main", "redirects": 1, "titles": "|".join(chunk)}, **kwargs).get("query", {})
        moved = {item["from"]: item["to"] for item in data.get("normalized", [])}
        moved.update({item["from"]: item["to"] for item in data.get("redirects", [])})
        pages = {page["title"]: page for page in data.get("pages", [])}
        for title in chunk:
            target = title
            for _ in range(3):                                       # normalised, then redirected
                target = moved.get(target, target)
            page = pages.get(target)
            if page is None or page.get("missing"):
                out[title] = Revision(title, None, None, None, missing=True)
                continue
            revision = (page.get("revisions") or [{}])[0]
            out[title] = Revision(title, page.get("pageid"), revision.get("revid"), revision.get("timestamp"))
    return out
