"""Builds the Holborn and St Pancras by-election's static result file, the
same "static/data/*.json, fetched directly by the frontend" convention
Denmark/Malta/Sweden/etc. already use (see app/services/sweden_client.py's
own ingestion/build_sweden_results.py split, which this mirrors exactly)
rather than the US's live DB-backed pipeline -- appropriate here since
this is a single real UK constituency by-election, not backed by any paid
feed, and every other UK by-election this app tracks (UK_BYELECTIONS in
map_app.js) is likewise plain static data, not DB-backed.

Real source: Democracy Club's own public Elections API -- see
app/services/uk_holborn_stpancras_client.py's own module docstring for the
confirmed-live endpoint and schema, including how the SAME endpoint serves
this app across the whole real lifecycle (provisional candidates -> locked
nominations -> declared result).

Produces app/static/data/uk_holborn_stpancras.json -- see
build_result_json's own docstring for its exact shape.

Usage:
  python -m ingestion.build_uk_holborn_stpancras_result
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from app.services import uk_holborn_stpancras_client as client
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"


def build_result_json(ballot: client.BallotResult) -> dict:
    """{electionDate, sopnPublished, candidatesLocked, declared,
    candidates: [{name, party, partyEcId, elected, votes}, ...], turnout,
    turnoutPct, totalElectorate, spoiltBallots, sourceUrl} -- votes/elected
    are null on every candidate until declared is true, same "never a
    fabricated placeholder number" convention as every other real
    ResultsProvider/country builder in this app."""
    return {
        "electionDate": ballot.election_date,
        "sopnPublished": ballot.sopn_published,
        "candidatesLocked": ballot.candidates_locked,
        "declared": ballot.declared,
        "candidates": [
            {
                "name": c.name,
                "party": c.party_name,
                "partyEcId": c.party_ec_id,
                "elected": c.elected,
                "votes": c.votes,
            }
            for c in ballot.candidates
        ],
        "turnout": ballot.turnout,
        "turnoutPct": ballot.turnout_pct,
        "totalElectorate": ballot.total_electorate,
        "spoiltBallots": ballot.spoilt_ballots,
        "sourceUrl": ballot.source_url,
    }


async def build_and_write_all() -> client.BallotResult:
    """Fetches Democracy Club's current live ballot data and rewrites
    uk_holborn_stpancras.json. Returns the parsed BallotResult so a caller
    (see app/services/uk_holborn_stpancras_updater.py, the recurring
    live-refresh loop) can decide its own next real polling interval from
    it -- tighter around poll close, looser once declared."""
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as http_client:
        data = await client.fetch_ballot(http_client)
    if data is None:
        raise RuntimeError("Real Democracy Club ballot not reachable -- aborting, not guessing")

    ballot = client.parse_ballot(data)
    result_json = build_result_json(ballot)

    # Atomic replace (see ingestion/atomic_write.py's own docstring for the
    # confirmed-live real bug this fixes elsewhere in this app, 2026-10-05
    # review B06 -- this file was missed at the time) -- a real concurrent
    # /static/ request or a mid-write crash must never observe a truncated/
    # half-written real result on election night.
    atomic_write_json(STATIC_DATA_DIR / "uk_holborn_stpancras.json", result_json)

    status = "DECLARED" if ballot.declared else ("nominations locked" if ballot.candidates_locked else "provisional")
    print(f"Wrote uk_holborn_stpancras.json ({len(ballot.candidates)} candidates, {status})")
    return ballot


async def main() -> None:
    await build_and_write_all()


if __name__ == "__main__":
    asyncio.run(main())
