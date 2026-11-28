"""Live FEC campaign-finance totals for a race's candidates.

See `FecCandidateMapping` in app/models/election.py for the stable
candidate -> FEC candidate-ID pointer (populated once by
ingestion/match_fec_candidates.py). Totals are never cached or stored
anywhere -- every call here hits OpenFEC's public API fresh, so a page
refresh always shows the candidate's most recently filed totals.

Scope: FEC only regulates FEDERAL campaigns (Senate/House) -- Governor and
other statewide offices are regulated, if at all, by each state's own
disclosure agency (wildly inconsistent from state to state), which this
integration does not attempt to cover. Only SENATE/HOUSE/HOUSE_SPECIAL
races are ever matched or fetched.

Set FEC_API_KEY for a real key (free, instant signup at
https://api.data.gov/signup -- 1,000 requests/hour); falls back to
OpenFEC's public DEMO_KEY otherwise (40 requests/hour, fine for occasional
use but not for matching hundreds of races at once).
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import httpx
from sqlalchemy.orm import Session

from app.models.election import Candidate, FecCandidateMapping, Race

FEC_BASE_URL = "https://api.open.fec.gov/v1"
FEC_CYCLE = 2026


def api_key() -> str:
    return os.environ.get("FEC_API_KEY", "DEMO_KEY")


def _fetch_candidate_totals(candidate: Candidate, fec_candidate_id: str) -> dict | None:
    try:
        resp = httpx.get(
            f"{FEC_BASE_URL}/candidate/{fec_candidate_id}/totals/",
            params={"api_key": api_key(), "cycle": FEC_CYCLE, "per_page": 1},
            timeout=8.0,
        )
        resp.raise_for_status()
        data = resp.json()
    except httpx.HTTPError:
        return None
    totals = (data.get("results") or [None])[0]
    if totals is None:
        return None
    return {
        "candidate_id": candidate.id,
        "candidate_name": candidate.name,
        "party": candidate.party,
        "photo_url": candidate.photo_url,
        "receipts": totals.get("receipts"),
        "disbursements": totals.get("disbursements"),
        "cash_on_hand": totals.get("last_cash_on_hand_end_period"),
        "coverage_end_date": totals.get("coverage_end_date"),
    }


def fetch_fundraising_for_race(db: Session, race: Race) -> dict | None:
    """Current FEC totals (receipts/disbursements/cash on hand) for each of
    this race's real candidates that has a stored FEC mapping. Returns
    None -- never a guessed number -- when no candidate in this race has
    been matched yet, or OpenFEC is unreachable for all of them.

    One OpenFEC request per candidate, fired concurrently (a thread pool,
    not asyncio -- matches this app's sync-throughout style elsewhere)
    rather than one after another -- a 2-candidate general race was taking
    ~6.5s sequentially (each request ~3s) purely from waiting on requests
    that don't depend on each other at all; run together it's bounded by
    the slowest single request instead of their sum.
    """
    candidates = [c for c in race.candidates if not c.withdrawn]
    if not candidates:
        return None

    mappings = {
        m.candidate_id: m
        for m in (
            db.query(FecCandidateMapping)
            .filter(FecCandidateMapping.candidate_id.in_([c.id for c in candidates]))
            .all()
        )
    }
    if not mappings:
        return None

    to_fetch = [(c, mappings[c.id].fec_candidate_id) for c in candidates if c.id in mappings]
    with ThreadPoolExecutor(max_workers=max(len(to_fetch), 1)) as pool:
        results = [
            r for r in pool.map(lambda pair: _fetch_candidate_totals(*pair), to_fetch)
            if r is not None
        ]

    if not results:
        return None

    # A real, sourced photo sorts first (same convention as every other
    # candidate list in this app -- see routes_map.py's _relevance_sort_key),
    # then by real fundraising receipts, same as before.
    results.sort(key=lambda r: (r["photo_url"] is None, -(r["receipts"] or 0)))
    return {"available": True, "candidates": results}
