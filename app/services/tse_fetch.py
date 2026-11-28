"""Polite, bounded fetching of TSE's unified result files.

TSE documents a ceiling of 100 requests per IP per second, a renewable 10-minute block for exceeding it, and a block for repeated incorrect (404) requests. Those are ceilings: this
fetcher stays far below them (config in country_sources.py, a few requests a second at most), sends conditional requests (an unchanged file costs a 304 and no parsing; TSE counts
those too, so they are spaced the same way), never retries while blocked, never hammers a 404, and only talks to the verified official host over https.

Nothing here decides what the data means: it returns bytes plus a status, and tse_results.py validates them.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urlparse

import requests

ALLOWED_HOSTS = ("resultados.tse.jus.br",)
USER_AGENT = "TheElectionTerminal/1.0 (election results map; polite polling)"
BLOCK_SECONDS = 10 * 60                   # TSE's documented block length
NOT_FOUND_RETRY_SECONDS = 5 * 60          # a 404 before publication is expected: look again, but not every cycle


@dataclass(frozen=True)
class FetchOutcome:
    url: str
    status: str                           # ok | not_modified | not_found | blocked | skipped | error
    http_status: int | None
    body: bytes | None                    # the (possibly cached) body for ok / not_modified
    etag: str | None = None
    last_modified: str | None = None
    detail: str = ""


class TseFetcher:
    def __init__(self, session: requests.Session | None = None, max_requests_per_second: float = 3.0, clock=time.monotonic, sleep=time.sleep, timeout: float = 20.0):
        self.session = session or requests.Session()
        self.min_interval = 1.0 / max_requests_per_second
        self.clock, self.sleep, self.timeout = clock, sleep, timeout
        self._last_request = 0.0
        self._cache: dict[str, tuple[str | None, str | None, bytes]] = {}      # url -> (etag, last-modified, body)
        self._not_found_until: dict[str, float] = {}
        self.blocked_until = 0.0
        self.requests_made = 0
        self.not_modified = 0

    # -- policy ----------------------------------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def allowed(url: str) -> bool:
        parsed = urlparse(url)
        return parsed.scheme == "https" and parsed.hostname in ALLOWED_HOSTS

    def is_blocked(self) -> bool:
        return self.clock() < self.blocked_until

    def _throttle(self) -> None:
        wait = self._last_request + self.min_interval - self.clock()
        if wait > 0:
            self.sleep(wait)
        self._last_request = self.clock()

    def _block(self, seconds: float) -> None:
        self.blocked_until = max(self.blocked_until, self.clock() + seconds)

    # -- fetch -----------------------------------------------------------------------------------------------------------------------------------------------------
    def fetch(self, url: str) -> FetchOutcome:
        if not self.allowed(url):
            return FetchOutcome(url, "skipped", None, None, detail="host not on the allowlist")
        if self.is_blocked():
            return FetchOutcome(url, "blocked", None, None, detail="in a back-off window; not requesting")
        if self._not_found_until.get(url, 0.0) > self.clock():
            return FetchOutcome(url, "skipped", None, None, detail="404 recently; not asking again yet")
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        cached = self._cache.get(url)
        if cached:
            if cached[0]:
                headers["If-None-Match"] = cached[0]
            if cached[1]:
                headers["If-Modified-Since"] = cached[1]
        self._throttle()
        self.requests_made += 1
        try:
            resp = self.session.get(url, headers=headers, timeout=self.timeout, allow_redirects=False)
        except requests.RequestException as exc:
            return FetchOutcome(url, "error", None, cached[2] if cached else None, detail=f"{type(exc).__name__}")
        code = resp.status_code
        if code == 304 and cached:
            self.not_modified += 1
            return FetchOutcome(url, "not_modified", 304, cached[2], etag=cached[0], last_modified=cached[1])
        if code == 200:
            etag, modified = resp.headers.get("ETag"), resp.headers.get("Last-Modified")
            self._cache[url] = (etag, modified, resp.content)
            self._not_found_until.pop(url, None)
            return FetchOutcome(url, "ok", 200, resp.content, etag=etag, last_modified=modified)
        if code == 404:
            self._not_found_until[url] = self.clock() + NOT_FOUND_RETRY_SECONDS
            return FetchOutcome(url, "not_found", 404, None, detail="not published (or a wrong path)")
        if code in (403, 429):
            retry_after = resp.headers.get("Retry-After", "")
            self._block(float(retry_after) if retry_after.isdigit() else BLOCK_SECONDS)
            return FetchOutcome(url, "blocked", code, None, detail="rate limit or block: backing off for 10 minutes")
        return FetchOutcome(url, "error", code, cached[2] if cached else None, detail=f"HTTP {code}")
