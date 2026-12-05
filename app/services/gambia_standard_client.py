"""The live count of The Gambia's presidential election, from the results file The Standard (standard.gm) publishes for its own election page: every one of
the 53 constituencies with its registered voters, its state (awaiting / provisional / declared) and, once reported, each candidate's votes. A provisional row
whose note begins "Partial" covers only some of the constituency's polling centres; the rest are whole constituency results. The Commission is the authority; it has no machine-readable feed of its own.

Real county-equivalent data: yes -- the feed is by constituency, and the constituencies group into the seven administrative areas.

The site's robots.txt allows this path (it disallows /api/, which is never used). Requests carry a generic client name only. The candidate photos in the feed
are the newspaper's own and are not used. The site refuses (403) some networks, the live site's server among them: a refusal is accepted, not worked around
-- the server does not ask again for REFUSAL_PAUSE. It reads the second source (app/services/gambia_alkamba_client.py) and, on the owner's instruction, a copy
of this file carried to it from the owner's laptop (app/services/gambia_relay.py).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import requests

logger = logging.getLogger(__name__)

FEED_URL = "https://standard.gm/wp-content/uploads/standard-elections/results.json"
PAGE_URL = "https://standard.gm/"
ELECTION_ID = "gm-presidential-2026"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
PUBLISHER = ("The Standard (standard.gm)", PAGE_URL)
REFUSAL_PAUSE = 6 * 3600
_refused_until = 0.0
STATES = ("awaiting", "provisional", "declared")


@dataclass(frozen=True)
class ConstituencyCount:
    id: str
    registered: int
    polling_centres: int | None
    status: str                          # awaiting | provisional | declared
    updated_at: str | None
    votes: dict[str, int] | None         # None until the constituency has reported
    publisher: str = ""
    partial: bool = False                # only some of the constituency's polling centres or streams are in
    note: str | None = None              # the source's own words about how much a partial count covers


@dataclass(frozen=True)
class Feed:
    generated_at: str | None
    last_result_at: str | None
    constituencies: dict[str, ConstituencyCount]
    withheld: list[str] = field(default_factory=list)      # constituencies whose published figures do not add up
    publishers: tuple[tuple[str, str], ...] = ()           # (name, page) of who was read


class Refused(RuntimeError):
    """The site said no to this network."""


def fetch(session: requests.Session | None = None) -> dict:
    """The raw file. The query value changes every 15 seconds, as the newspaper's own page asks for it, so a cache never serves an old count."""
    global _refused_until
    if time.time() < _refused_until:
        raise Refused("The Standard refused this network; not asking again yet")
    response = (session or requests).get(FEED_URL, params={"v": int(time.time() // 15)}, headers=HEADERS, timeout=30)
    if response.status_code in (401, 403, 429, 451):
        _refused_until = time.time() + REFUSAL_PAUSE
        raise Refused(f"The Standard answered {response.status_code}")
    response.raise_for_status()
    return response.json()


def _count(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"not a count: {value!r}")
    return value


def parse(payload: dict, *, candidate_ids: set[str], constituency_ids: set[str]) -> Feed:
    """Checks the file is the election and the places this map holds. A different election, a constituency list that does not match or an unknown candidate
    rejects the whole file (the last good count stays). A single constituency whose figures cannot be true -- its votes do not add up to its own total, or
    exceed its registered voters -- is withheld and named."""
    election = payload.get("election") or {}
    if election.get("id") != ELECTION_ID:
        raise ValueError(f"not the 2026 presidential results file: {election.get('id')!r}")
    rows = {row.get("id"): row for row in payload.get("constituencies") or []}
    if set(rows) != constituency_ids:
        raise ValueError(f"the file's constituencies do not match the map's: {sorted(map(str, set(rows) ^ constituency_ids))}")
    out: dict[str, ConstituencyCount] = {}
    withheld: list[str] = []
    for key, row in rows.items():
        registered = _count(row.get("registered"))
        status = row.get("status")
        if status not in STATES:
            raise ValueError(f"unknown constituency state {status!r} for {key}")
        votes = None
        if status != "awaiting" and row.get("votes"):
            unknown = set(row["votes"]) - candidate_ids
            if unknown:
                raise ValueError(f"votes for candidates not on this ballot in {key}: {sorted(unknown)}")
            counted = {c: _count(v) for c, v in row["votes"].items()}
            total = sum(counted.values())
            stated = row.get("total")
            if (stated is not None and stated != total) or (registered and total > registered):
                logger.warning("The Standard's figures for %s do not add up (votes %s, total %s, registered %s); withheld", key, total, stated, registered)
                withheld.append(key)
            elif total > 0:
                votes = counted
        note = str(row.get("note") or "").strip()
        partial = bool(votes) and status != "declared" and note.lower().startswith("partial")
        out[key] = ConstituencyCount(key, registered, row.get("polling_centres"), status if votes else "awaiting", row.get("updated_at") if votes else None, votes,
                                     PUBLISHER[0], partial, note[:160] if partial else None)
    return Feed(payload.get("generated_at"), payload.get("last_result_at"), out, sorted(withheld), (PUBLISHER,))
