"""The Standard's count carried to the live server. The Standard refuses the server's network, so on the owner's instruction (5 December 2026) the owner's laptop
reads its results file, under the same generic client name, and hands the server a copy (scripts/gambia_relay.py). The server's builder reads that copy as one
of its sources, merges it with the others and stays the only writer of the public file. A copy older than MAX_AGE is not used (constituencies already taken
from it stay), and every figure is checked again here.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from app.services import gambia_standard_client as standard

logger = logging.getLogger(__name__)

PATH = Path(__file__).resolve().parents[2] / "data" / "gambia_relay.json"
MAX_AGE = timedelta(minutes=30)


def to_json(feed: standard.Feed, now: datetime) -> dict:
    return {
        "sentAt": now.isoformat(), "publisher": list(feed.publishers[0]), "generatedAt": feed.generated_at, "lastResultAt": feed.last_result_at,
        "withheld": feed.withheld,
        "constituencies": {key: {"registered": c.registered, "pollingCentres": c.polling_centres, "status": c.status, "updatedAt": c.updated_at, "votes": c.votes,
                                 "partial": c.partial, "note": c.note} for key, c in feed.constituencies.items()},
    }


def from_json(payload: dict, *, candidate_ids: set[str], constituency_ids: set[str]) -> standard.Feed:
    rows = payload.get("constituencies") or {}
    if set(rows) != constituency_ids:
        raise ValueError("the relayed copy's constituencies do not match the map's")
    publisher = tuple(payload.get("publisher") or ())
    if publisher != standard.PUBLISHER:
        raise ValueError(f"the relayed copy is not from a source this relays: {publisher!r}")
    out: dict[str, standard.ConstituencyCount] = {}
    for key, row in rows.items():
        registered = standard._count(row.get("registered"))
        status = row.get("status")
        if status not in standard.STATES:
            raise ValueError(f"unknown constituency state {status!r} for {key}")
        votes = row.get("votes")
        if votes is not None:
            if set(votes) - candidate_ids:
                raise ValueError(f"votes for candidates not on this ballot in {key}")
            votes = {c: standard._count(v) for c, v in votes.items()}
            if registered and sum(votes.values()) > registered:
                raise ValueError(f"more votes than voters in {key}")
        partial = bool(votes) and bool(row.get("partial"))
        out[key] = standard.ConstituencyCount(key, registered, row.get("pollingCentres"), status if votes else "awaiting", row.get("updatedAt") if votes else None, votes,
                                              publisher[0], partial, str(row.get("note") or "")[:160] if partial else None)
    return standard.Feed(payload.get("generatedAt"), payload.get("lastResultAt"), out, sorted(set(payload.get("withheld") or []) & constituency_ids), (publisher,))


def read(*, candidate_ids: set[str], constituency_ids: set[str], now: datetime, path: Path = PATH) -> standard.Feed | None:
    """The copy on this machine, if there is a recent one."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("The relayed copy could not be read", exc_info=True)
        return None
    try:
        if now - datetime.fromisoformat(payload["sentAt"]) > MAX_AGE:
            return None
        return from_json(payload, candidate_ids=candidate_ids, constituency_ids=constituency_ids)
    except (KeyError, TypeError, ValueError):
        logger.warning("The relayed copy was rejected", exc_info=True)
        return None
