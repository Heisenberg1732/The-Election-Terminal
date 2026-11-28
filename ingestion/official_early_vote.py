"""Shared plumbing for the official state early-vote adapters (improvements.txt, U.S. early voting expansion, stage C): conditional downloads, size caps, and the common output shape.

Each adapter publishes `app/static/data/early_vote_official_<state>.json`:
  {"builtAt", "source": {name, url, authority: "official"}, "states": {ST: {"asOf", "asOfDate", "checkedAt", "status", "sourceModified": {url: Last-Modified},
     "categories": {"returned"|"inperson"|"outstanding": {"snapshotDate", "statewide": {party: n}, "counties": {name: {party: n}}, "definition": "..."}},
     "demographics": {...}?}}, "report": {...}}
Party labels match civicAPI's ("Democratic", "Republican", "No Party Affiliation", "Other") so the map reads either source the same way. A source is used for a category only when it is at
least as recent as the aggregator's; the two are never added together (they describe the same ballots).

Downloads are polite: one HEAD per file per check, the body only when Last-Modified/ETag moved, a response-size cap, a timeout, no personal voter rows kept (these exports are aggregates). Plain
local Python -- no model calls. Network access is injected (`get`/`head`) so tests use saved fixtures.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import requests

from ingestion.atomic_write import atomic_write_json

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
USER_AGENT = "TheElectionTerminal/1.0 (public election map; official early-vote aggregates)"
TIMEOUT = (5, 60)
MAX_BYTES = 80 * 1024 * 1024
SPACING_SECONDS = 0.5


class OfficialSourceError(RuntimeError):
    """A check that could not be completed or whose data failed a validator; the last good file stays."""


def previous(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def head(url: str, *, get_head: Callable = requests.head, sleep: Callable[[float], None] = time.sleep) -> str | None:
    """The file's Last-Modified/ETag token (None when the server gives neither). Raises OfficialSourceError on failure."""
    sleep(SPACING_SECONDS)
    try:
        response = get_head(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, allow_redirects=True)
    except requests.RequestException as exc:
        raise OfficialSourceError(f"{url}: {exc}") from exc
    if response.status_code >= 400:
        raise OfficialSourceError(f"{url}: HTTP {response.status_code}")
    return response.headers.get("Last-Modified") or response.headers.get("ETag")


def fetch_lines(url: str, *, get: Callable = requests.get, sleep: Callable[[float], None] = time.sleep):
    """Streams a text file line by line (UTF-8, BOM tolerant) with a size cap; yields (line) and sets nothing else. Raises OfficialSourceError on failure."""
    sleep(SPACING_SECONDS)
    try:
        response = get(url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, stream=True)
    except requests.RequestException as exc:
        raise OfficialSourceError(f"{url}: {exc}") from exc
    if response.status_code >= 400:
        raise OfficialSourceError(f"{url}: HTTP {response.status_code}")
    seen = 0
    try:
        for raw in response.iter_lines(decode_unicode=False):
            seen += len(raw) + 1
            if seen > MAX_BYTES:
                raise OfficialSourceError(f"{url}: larger than {MAX_BYTES} bytes")
            yield raw.decode("utf-8-sig", errors="replace")
    except requests.RequestException as exc:
        raise OfficialSourceError(f"{url}: {exc}") from exc


def fetch_text(url: str, **kwargs) -> str:
    return "\n".join(fetch_lines(url, **kwargs))


def stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).isoformat()


def write(path: Path, data: dict) -> None:
    atomic_write_json(path, data)
