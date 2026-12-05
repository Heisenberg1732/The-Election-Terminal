"""The second source of The Gambia's live presidential count: the results desk of The Alkamba Times (elections2026.alkambatimes.com), which enters the
constituency results of 5 December 2026 as they are announced and serves them to its own election page. It is read because The Standard
(app/services/gambia_standard_client.py) refuses requests from the live site's server.

Real county-equivalent data: yes -- one row per constituency. A row still `counting` (some of its polling stations in) is a partial count, marked as one. The
desk's rows are `provisional` here until it marks the whole count `complete`.

Requests carry a generic client name only; the desk's own preview route is never touched.
"""
from __future__ import annotations

import logging
from datetime import datetime

import requests

from app.services import gambia_standard_client as standard

logger = logging.getLogger(__name__)

FEED_URL = "https://elections2026.alkambatimes.com/api/feed"
BALLOT_URL = "https://elections2026.alkambatimes.com/data/ballot.json"
PAGE_URL = "https://elections2026.alkambatimes.com/"
PUBLISHER = ("The Alkamba Times (alkambatimes.com)", PAGE_URL)
SHOWING = ("closed", "showing", "paused", "complete")
# The desk's spelling of each candidate still standing. Its vote columns are numbered by its ballot list, which is read with the results and must name exactly these.
THEIR_NAMES = {
    "Isatou Touray": "isatou-touray", "Talib Ahmed Bensouda": "talib-ahmed-bensouda", "Ebrima Tabora Manneh": "ebrima-tabora-manneh",
    "ANM Ousainu Darboe": "ousainu-darboe", "Adama Barrow": "adama-barrow", "Lamin J. Darbo": "lamin-j-darbo", "Almameh Gibba": "almameh-gibba",
}


def fetch(session: requests.Session | None = None) -> tuple[dict, list]:
    """(the results document, the desk's ballot list)."""
    client = session or requests
    answers = []
    for url in (FEED_URL, BALLOT_URL):
        response = client.get(url, headers=standard.HEADERS, timeout=30)
        response.raise_for_status()
        answers.append(response.json())
    return answers[0], answers[1]


def vote_columns(ballot: list) -> dict[str, str]:
    """{'v_<ballot order>': candidate id} for the candidates standing."""
    standing = {row.get("name"): row.get("order") for row in ballot or [] if row.get("status") == "Standing"}
    if set(standing) != set(THEIR_NAMES):
        raise ValueError(f"the desk's ballot does not match this one: {sorted(map(str, set(standing) ^ set(THEIR_NAMES)))}")
    return {f"v_{order}": THEIR_NAMES[name] for name, order in standing.items()}


def parse(document: dict, ballot: list, *, registered: dict[str, tuple[int, int | None]]) -> standard.Feed:
    """`registered` is this map's {constituency id: (registered voters, polling centres)}. An unknown constituency or a ballot that differs rejects the whole
    document, a paused desk is a failed read (the last good count stays), and a constituency with more votes than voters is withheld and named."""
    showing = document.get("showing") or "closed"
    if showing not in SHOWING or showing == "paused":
        raise ValueError(f"the desk is not showing results: {showing!r}")
    columns = vote_columns(ballot)
    latest: dict[str, tuple[tuple[bool, datetime], str, dict, str | None]] = {}      # ((whole, entered), time as sent, votes, partial note)
    for row in (document.get("rows") or []) if showing != "closed" else []:
        key = str(row.get("constituency") or "").strip().lower().replace(" ", "-")
        if key not in registered:
            raise ValueError(f"a constituency this map does not have: {row.get('constituency')!r}")
        state = row.get("state")
        note = None
        if state == "counting":
            stations_in, stations = standard._count(row.get("stations_in")), standard._count(row.get("stations_total"))
            if not 1 <= stations_in < stations:
                continue
            note = f"Partial: {stations_in} of {stations} polling stations"
        elif state != "declared":
            continue
        votes = {candidate: standard._count(row.get(column) or 0) for column, candidate in columns.items()}
        stamp = str(row.get("at"))
        rank = (note is None, datetime.fromisoformat(stamp.replace("Z", "+00:00")))      # a whole result outranks any partial one, then the latest entered
        if sum(votes.values()) > 0 and (key not in latest or rank > latest[key][0]):
            latest[key] = (rank, stamp, votes, note)
    status = "declared" if showing == "complete" else "provisional"
    out: dict[str, standard.ConstituencyCount] = {}
    withheld: list[str] = []
    for key, (voters, centres) in registered.items():
        found = latest.get(key)
        if found and voters and sum(found[2].values()) > voters:
            logger.warning("The Alkamba Times' figures for %s exceed its registered voters; withheld", key)
            withheld.append(key)
            found = None
        note = found[3] if found else None
        out[key] = standard.ConstituencyCount(key, voters, centres, ("provisional" if note else status) if found else "awaiting", found[1] if found else None,
                                              found[2] if found else None, PUBLISHER[0], bool(note), note)
    newest = max((found for key, found in latest.items() if key not in withheld), default=None, key=lambda found: found[0][1])
    return standard.Feed(document.get("generated_at"), newest[1] if newest else None, out, sorted(withheld), (PUBLISHER,))
