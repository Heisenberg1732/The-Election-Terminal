"""NBC News's early-vote tracker figures, read from nbcnews.com's own public state-results API (the same endpoint family `app/services/nbc_client.py` already uses for race results).

Each state's results document carries an `earlyVoteData` block (NBC credits TargetSmart for the voter-file data behind it): mail ballots and early in-person votes cast, ballots requested, the share of
registered voters who have voted, and the party-registration split of ballots requested and cast. It is STATEWIDE ONLY -- NBC publishes no county breakdown of early voting (its national early-vote
page is subscriber-gated and draws on the same state documents) -- so it feeds the state panel, while the county map comes from civicAPI. `partyAffiliationSource` says whether the party split is the
state's own registration ("state") or modeled by TargetSmart; that is passed through and shown, never hidden.

Only real counts are read: percentages NBC rounds (the requested-ballot party split) stay percentages, and anything absent stays absent. NBC's editorial calls and ratings in the same document are ignored.
Network access is injected (`get`) so tests never touch the live site.
"""
from __future__ import annotations

import time
from typing import Callable

import requests

BASE = "https://www.nbcnews.com/firecracker/api/v2/state-results/2026-elections"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
SPACING_SECONDS = 0.5
TIMEOUT = (5, 60)


class NbcEarlyVoteError(RuntimeError):
    """A fetch that could not be completed; never read as 'NBC has nothing for this state'."""


def state_slug(state_name: str) -> str:
    return state_name.lower().replace(" ", "-")


def _party_percentages(blocks: list | None) -> dict[str, int] | None:
    """{"dem": pct, "rep": pct, "other": pct} from the 'Party registration' block NBC rounds to whole percents."""
    for block in blocks or []:
        if block.get("name") != "Party registration":
            continue
        out = {}
        for value in block.get("values", []):
            key = {"Democrats": "dem", "Republicans": "rep", "Other": "other"}.get(value.get("description"))
            if key and isinstance(value.get("value"), (int, float)):
                out[key] = int(value["value"])
        return out or None
    return None


DEMOGRAPHIC_BLOCKS = {"Age": "age", "Gender": "gender"}


def _demographics(blocks: list | None) -> dict | None:
    """{"age": [{"label", "pct", "votes"}], "gender": [...]} from NBC's "Age" / "Gender" blocks of ballots cast (or requested). `pct` is the whole-percent share NBC publishes and `votes` NBC's own rounded text
    ("1.15M"); both are kept as published, "Unknown" stays its own group, and a block with no values is absent (never zeros)."""
    out: dict[str, list[dict]] = {}
    for block in blocks or []:
        key = DEMOGRAPHIC_BLOCKS.get(block.get("name"))
        if not key:
            continue
        rows = [{"label": v.get("description"), "pct": v.get("value"), "votes": v.get("votes")} for v in block.get("values", []) if v.get("description") and isinstance(v.get("value"), (int, float))]
        if rows:
            out[key] = rows
    return out or None


def parse(document: dict) -> dict | None:
    """The early-vote facts of one state-results document, or None when it has no early-vote block with votes or requests in it."""
    block = document.get("earlyVoteData")
    if not isinstance(block, dict):
        return None
    cast = block.get("votesCast")
    requested = block.get("ballotRequests")
    if not cast and not requested:
        return None
    party_cast = {key: (block.get(key) or {}).get("votesCast") for key in ("dem", "rep", "other")}
    return {
        "cast": cast, "requested": requested, "mail_cast": block.get("absentee"), "in_person_cast": block.get("early"),
        "registered": block.get("registered"), "pct_of_registered": block.get("pctEarlyVotesOfRegistered"),
        "party_cast": party_cast if all(isinstance(v, int) for v in party_cast.values()) and (sum(party_cast.values()) > 0 or not cast) else None,
        "party_requested_pct": _party_percentages(block.get("ballotRequestedData")),
        "party_source": block.get("partyAffiliationSource"),
        "demographics_cast": _demographics(block.get("ballotCastData")),
        "demographics_requested": _demographics(block.get("ballotRequestedData")),
        "last_modified": document.get("earlyVoteLastModified"),
    }


NOT_MODIFIED = object()       # the server confirmed the document is unchanged since the ETag we sent: nothing was downloaded


def fetch_state(state_name: str, *, etag: str | None = None, get: Callable = requests.get, sleep: Callable[[float], None] = time.sleep):
    """Parsed early-vote facts (with the document's `etag`) for one state; None when NBC has no page/early-vote block for it; NOT_MODIFIED when `etag` still matches (HTTP 304, no body).
    The state-results document is large (about 12 MB decoded, ~0.8 MB gzipped) and carries race data this app does not use, so an unchanged one is never downloaded again.
    Network failures and server errors raise."""
    sleep(SPACING_SECONDS)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if etag:
        headers["If-None-Match"] = etag
    try:
        response = get(f"{BASE}/{state_slug(state_name)}-results", headers=headers, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise NbcEarlyVoteError(f"{state_name}: {exc}") from exc
    if response.status_code == 304:
        return NOT_MODIFIED
    if response.status_code == 404:
        return None
    if response.status_code >= 400:
        raise NbcEarlyVoteError(f"{state_name}: HTTP {response.status_code}")
    try:
        facts = parse(response.json())
    except ValueError as exc:
        raise NbcEarlyVoteError(f"{state_name}: not JSON") from exc
    if facts is not None:
        facts["etag"] = response.headers.get("ETag")
    return facts
