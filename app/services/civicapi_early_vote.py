"""Early-vote counts from civicAPI's free Early Vote Tracker (https://civicapi.org/early-vote) -- the same no-key elections API `ingestion/load_civicapi.py` already uses for primary results.

civicAPI collects each state's own published early-voting file (mail ballots requested and returned, in-person early votes), with the voter's registered party where the state publishes it, and for
many states per county. Three categories exist per state: `requested` (mail ballots requested), `returned` (mail ballots returned/accepted) and `inperson` (in-person early votes). A state publishes
only some of them; `capabilities` says which party/demographic splits it provides. Counts are of BALLOTS BY REGISTERED PARTY, never votes by candidate -- no early-vote file says how anyone voted.

`snapshot_date` is civicAPI's own date for the numbers (not when this app asked). A region keyed "Unspecified" means the state does not publish party for that count.
Network access is injected (`get`) so the tests never touch the live service.
"""
from __future__ import annotations

import time
from typing import Callable

import requests

BASE = "https://civicapi.org/api/v2/early-vote"
USER_AGENT = "TheElectionTerminal/1.0 (public election map; early-vote refresh)"
CATEGORIES = ("requested", "returned", "inperson")
SPACING_SECONDS = 0.3
TIMEOUT = (5, 30)


class EarlyVoteFetchError(RuntimeError):
    """A fetch that could not be completed; never read as 'this state has no early voting'."""


def _get_json(path: str, *, get: Callable = requests.get, sleep: Callable[[float], None] = time.sleep, params: dict | None = None) -> dict | None:
    """The JSON body, or None for a state/category/date civicAPI has nothing for (HTTP 404 or an `error` body). Network failures and other statuses raise."""
    sleep(SPACING_SECONDS)
    try:
        response = get(f"{BASE}/{path}", params=params, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise EarlyVoteFetchError(f"{path}: {exc}") from exc
    if response.status_code == 404:
        return None
    if response.status_code >= 400:
        raise EarlyVoteFetchError(f"{path}: HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError as exc:
        raise EarlyVoteFetchError(f"{path}: not JSON") from exc
    if not isinstance(body, dict) or body.get("error"):
        return None
    return body


def _votes(parties: dict) -> dict[str, int]:
    return {party: int(info.get("votes") or 0) for party, info in (parties or {}).items() if isinstance(info, dict)}


def fetch_national(category: str, **kwargs) -> dict | None:
    """{snapshot_date, states: {ST: {party: votes}}} for one category, from the single national document."""
    body = _get_json(f"US/{category}", **kwargs)
    if body is None:
        return None
    return {"snapshot_date": body.get("snapshot_date"), "states": {st: _votes(parties) for st, parties in (body.get("regions") or {}).items()}}


def fetch_state(state: str, category: str, *, year: int | None = None, date: str | None = None, **kwargs) -> dict | None:
    """{snapshot_date, statewide: {party: votes}, regions: {county name: {party: votes}}} for one state and category; with `year`/`date` the historical snapshot (e.g. 2022 on its election day)."""
    path = f"historical/{year}/{state}/{category}" if year else f"{state}/{category}"
    body = _get_json(path, params={"date": date} if year and date else None, **kwargs)
    if body is None:
        return None
    return {
        "snapshot_date": body.get("snapshot_date"),
        "statewide": _votes(body.get("statewide_total") or {}),
        "regions": {name: _votes(parties) for name, parties in (body.get("regions") or {}).items()},
    }
