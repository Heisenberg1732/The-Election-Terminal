"""NBC's race call for a U.S. House general-election runoff, accepted the way November 3's were (app/services/live_priority.py).

The November 3 call feed covers that date only, so a December runoff could be called only once the trailing candidate could no longer catch up with every vote still out,
hours after the networks. This reads the runoff's own NBC page and marks `network_call` on the candidate NBC has projected. live_updater then calls the race
(NETWORK_PROJECTION) only if that candidate also leads our own count.

Only a call is taken, never a vote figure. Anything that does not match the race exactly (another date, district, preview data, a name that fits nobody) means no call.
"""
from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import date

import httpx

from app.models.election import ElectionType, OfficeType
from app.services import nbc_client
from app.services.us_general_results import name_key

LOG = logging.getLogger(__name__)
NOVEMBER_2026 = date(2026, 11, 3)
STATES = {"13": ("georgia", "GA"), "22": ("louisiana", "LA")}       # the states whose U.S. House general elections can go to a runoff
PARTIES = {"gop": "REP", "dem": "DEM"}
TTL = 15.0
_cache: dict[str, tuple[float, dict | None]] = {}


def applies(race) -> bool:
    return bool(
        race.election_date is not None and race.election_date > NOVEMBER_2026 and race.is_runoff
        and race.election_type == ElectionType.GENERAL and race.office.type == OfficeType.HOUSE
        and race.office.district and race.office.state_fips in STATES
    )


def page_url(race) -> str:
    slug, _ = STATES[race.office.state_fips]
    return f"{nbc_client.BASE_URL}/{race.election_date.year}-elections/{slug}-us-house-district-{int(race.office.district)}-runoff-results"


def projected_winner(data: dict | None, race) -> int | None:
    """The Candidate.id NBC has projected on this runoff's page, or None."""
    if not isinstance(data, dict):
        return None
    _, abbr = STATES[race.office.state_fips]
    day = race.election_date.isoformat()
    if (data.get("enableLivePreview") is True or data.get("isRunoff") is not True or data.get("stateAbbr") != abbr
            or str(data.get("electionSeason")) != str(race.election_date.year) or data.get("electionDate") != day):
        return None
    entries = data.get("races") or []
    if len(entries) != 1:
        return None
    summary = entries[0].get("summary") or {}
    if (entries[0].get("electionDate") != day or summary.get("officeCode") != "H"
            or str(summary.get("district")) != str(int(race.office.district)) or summary.get("callStatusCode") != "P"):
        return None
    called = [c for c in summary.get("candidates") or [] if c.get("isWinner") is True and c.get("callStatus") == "P"]
    if len(called) != 1:
        return None
    matches = [c for c in race.candidates if not c.withdrawn and name_key(c.name) == name_key(called[0].get("name"))
               and str(c.party).upper() == PARTIES.get(str(called[0].get("party")).lower(), str(called[0].get("party")).upper())]
    return matches[0].id if len(matches) == 1 else None


async def with_call(race, records, client: httpx.AsyncClient):
    """`records` with NBC's projected winner marked on its statewide row; unchanged when there is no call or the page cannot be read."""
    if not records or not applies(race):
        return records
    url = page_url(race)
    cached = _cache.get(url)
    if cached is None or time.monotonic() - cached[0] >= TTL:
        data = None
        try:
            response = await client.get(url, headers=nbc_client.HEADERS, timeout=5.0)
            if response.status_code == 200:
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            LOG.info("runoff call page unreadable for race %s: %s", race.id, type(exc).__name__)
        cached = _cache[url] = (time.monotonic(), data)
    winner = projected_winner(cached[1], race)
    if winner is None:
        return records
    return [replace(r, network_call=True) if r.county_fips is None and r.candidate_id == winner else r for r in records]
