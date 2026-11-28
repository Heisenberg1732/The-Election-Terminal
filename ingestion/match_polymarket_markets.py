"""Finds which Polymarket event corresponds to each of this app's races
that has real polling data, and records the stable event_id/slug pointer
as a PolymarketMapping row (app/models/election.py). The actual odds are
never stored here -- see app/services/polymarket_service.py for the
always-live fetch used at request time.

Uses Polymarket's public Gamma API (no key required, confirmed via curl
against https://gamma-api.polymarket.com):
  GET /public-search?q=<query>&limit_per_type=N   -- candidate events
  (each hit already embeds its full `markets` array, so no second call
  is needed to see per-candidate outcomePrices/groupItemTitle/volume)

Matching is deliberately conservative, per CLAUDE.md's no-fabrication
rule: an event is only kept when its slug clears the state/office/kind
filters below AND at least one of its real (volume > 0) candidate
sub-markets matches one of this race's actual Candidate rows by last
name. A race that can't be confidently matched is simply left unmapped --
the polling page then shows "No Polymarket market found", never a guess.

Usage:
  python -m ingestion.match_polymarket_markets              # dry run, all races with real polling
  python -m ingestion.match_polymarket_markets --commit      # actually write matches
  python -m ingestion.match_polymarket_markets --race-id 19 --commit   # one race, for debugging
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone

import httpx

from app.db import SessionLocal, init_db
from app.models.election import OfficeType, PolymarketMapping, Race, State
from app.services import polling_service
from app.services.polymarket_service import match_markets_to_candidates

GAMMA_BASE_URL = "https://gamma-api.polymarket.com"

# Slugs containing any of these describe a DIFFERENT bet than "who wins this
# race" (margin size, whether a runoff happens, first-round-only outcomes,
# combined multi-leg bets) -- excluded regardless of which race we're
# matching, since none of them carry a clean per-candidate win probability.
_ALWAYS_EXCLUDE_SLUG_TERMS = [
    "margin-of-victory", "first-round", "combo", "will-there-be-a-run-off",
    "which-party-will-win", "control-of-the-senate", "control-of-the-house",
]

_OFFICE_QUERY_WORD = {
    OfficeType.SENATE: "senate",
    OfficeType.GOVERNOR: "governor",
    OfficeType.HOUSE: "house",
    OfficeType.HOUSE_SPECIAL: "house special election",
}


def _search_events(query: str, limit: int = 8) -> list[dict]:
    resp = httpx.get(
        f"{GAMMA_BASE_URL}/public-search",
        params={"q": query, "limit_per_type": limit},
        timeout=10.0,
    )
    resp.raise_for_status()
    return resp.json().get("events") or []


def _candidate_events(events: list[dict], state_name: str) -> list[dict]:
    out = []
    for e in events:
        slug = e.get("slug", "")
        if any(term in slug for term in _ALWAYS_EXCLUDE_SLUG_TERMS):
            continue
        if state_name.lower().replace(" ", "-") not in slug:
            continue
        out.append(e)
    return out


def find_mapping_for_race(db, race: Race) -> tuple[str, str] | None:
    """Returns (event_id, event_slug) or None. Prints its reasoning as it
    goes, since this is meant to be reviewed, not blindly trusted."""
    office = race.office
    state = db.get(State, office.state_fips)
    if state is None or office.type not in _OFFICE_QUERY_WORD:
        return None

    office_word = _OFFICE_QUERY_WORD[office.type]
    candidates = [c for c in race.candidates if not c.withdrawn]
    if not candidates:
        return None

    if race.election_type.value == "PRIMARY":
        party_word = {"DEM": "democratic", "REP": "republican"}.get(race.party or "", None)
        if party_word is None:
            return None  # blanket primaries / third-party primaries: too little Polymarket coverage to bother
        query = f"{state.name} {party_word} {office_word} primary"
    else:
        query = f"{state.name} {office_word} election"

    try:
        events = _search_events(query)
    except httpx.HTTPError as exc:
        print(f"  [race {race.id}] search failed: {exc}")
        return None

    candidate_events = _candidate_events(events, state.name)
    if race.election_type.value == "PRIMARY":
        candidate_events = [e for e in candidate_events if "primary" in e.get("slug", "")]
    else:
        candidate_events = [e for e in candidate_events if "primary" not in e.get("slug", "")]

    if not candidate_events:
        print(f"  [race {race.id}] {state.abbr} {office_word}: no candidate events for query {query!r}")
        return None

    # Disambiguate near-duplicates (e.g. Michigan's senate-election-winner
    # vs us-senate-election-winner) by preferring whichever has more of our
    # own candidates matched, then higher volume.
    scored = []
    for e in candidate_events:
        matched = match_markets_to_candidates(e, candidates)
        scored.append((len(matched), e.get("volume") or 0, e, matched))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)

    best_count, best_volume, best_event, best_matched = scored[0]
    if best_count == 0:
        print(f"  [race {race.id}] {state.abbr} {office_word}: candidate events found but no name matched "
              f"(tried: {[e.get('slug') for e in candidate_events]})")
        return None

    matched_names = ", ".join(f"{c.name} -> {title}" for c, title, _prob, _vol, _market in best_matched)
    print(f"  [race {race.id}] {state.abbr} {office_word} ({race.election_type.value}"
          f"{f' {race.party}' if race.party else ''}): matched '{best_event.get('slug')}' -- {matched_names}")
    return str(best_event["id"]), best_event["slug"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", action="store_true", help="Write matches to the database (default: dry run)")
    parser.add_argument("--race-id", type=int, default=None, help="Only match this one race")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        if args.race_id is not None:
            races = [r for r in [db.get(Race, args.race_id)] if r is not None]
        else:
            race_ids = sorted({rid for (rid,) in db.query(Race.id).join(Race.polls).distinct().all()})
            races = [db.get(Race, rid) for rid in race_ids]
            races = [r for r in races if r is not None and polling_service.average_polling(db, r) is not None]

        print(f"Checking {len(races)} race(s) for a Polymarket match...")
        n_matched = 0
        for race in races:
            found = find_mapping_for_race(db, race)
            time.sleep(0.3)  # be polite to the public API
            if found is None:
                continue
            event_id, event_slug = found
            n_matched += 1
            if args.commit:
                existing = db.get(PolymarketMapping, race.id)
                if existing:
                    existing.event_id = event_id
                    existing.event_slug = event_slug
                    existing.matched_at = datetime.now(timezone.utc)
                else:
                    db.add(PolymarketMapping(
                        race_id=race.id,
                        event_id=event_id,
                        event_slug=event_slug,
                        matched_at=datetime.now(timezone.utc),
                    ))
        if args.commit:
            db.commit()
            print(f"Committed {n_matched} mapping(s).")
        else:
            print(f"Dry run: {n_matched} race(s) would be mapped. Re-run with --commit to write them.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
