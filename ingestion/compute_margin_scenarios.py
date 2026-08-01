"""Computes and writes the two Margin Map hypothetical scenarios for every
state — "Hypothetical Republican Victory" and "Hypothetical Democratic
Victory," each a generic-R-vs-generic-D race decided by exactly 51%-49% —
from real HistoricalCountyResult rows (see ingestion/
load_historical_county_results.py) via app/services/margin_scenario_service.

Unlike every other ingestion script here, this one is NOT CSV-driven: it
reads already-loaded HistoricalCountyResult rows straight from the DB,
computes, and writes directly. Reuses the exact Office/Race/Candidate/
ResultSnapshot pattern ingestion/load_ballot_measures.py established (one
Office(type=..., district=<scenario key>, title=..., description=...) + one
Race(GENERAL) + two Candidate rows + statewide/county ResultSnapshot rows)
— so the whole existing county-choropleth/race-results/county-detail
pipeline needs zero changes; "Generic Republican"/"Generic Democrat" reuse
the app's real REP/DEM colors directly.

Idempotent re-run by design: as more HistoricalCountyResult rows land over
future rounds (Phase 2's Senate/Governor backfill), re-running this script
recomputes and updates every state's scenario rows in place, no
re-architecture needed. A state with no usable HistoricalCountyResult data
yet is simply skipped — no Office/Race is created until there's real data
to back it, per CLAUDE.md's no-fabrication rule.

election_date is a fixed sentinel (2000-01-01), not the ingestion run date
— this is load-bearing, not cosmetic: app/services/ticker_service.py's
_result_items renders any Race whose election_date falls in
[today, today-1] as a live/called result in the site-wide ticker, with no
office_type exclusion. A date far outside any real election cycle keeps
this scenario data from ever being mistaken for a real result there.

Usage:
  python -m ingestion.compute_margin_scenarios
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from app.db import SessionLocal, init_db
from app.models.election import (
    Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot, State,
)
from app.services import margin_scenario_service

# A fixed sentinel, deliberately never "today" — see module docstring.
SENTINEL_ELECTION_DATE = date(2000, 1, 1)

SCENARIO_META = {
    "GOP_51": {"party_label": "Republican", "target_share": margin_scenario_service.SCENARIOS["GOP_51"]},
    "DEM_51": {"party_label": "Democratic", "target_share": margin_scenario_service.SCENARIOS["DEM_51"]},
}


def _description(party_label: str, target_share: float) -> str:
    pct = round(target_share * 100) if party_label == "Republican" else round((1 - target_share) * 100)
    return (
        f"Modeled scenario: a generic {party_label} candidate wins this state's "
        f"statewide two-party vote with exactly {pct}%. County-by-county "
        "distribution is a uniform partisan swing (the same core technique "
        "behind \"Uniform National Swing\" psephology) applied to each "
        "county's average lean across presidential, U.S. Senate, and "
        "Governor elections since 2000, calibrated so the statewide total "
        f"lands on exactly {pct}%. This is a modeled scenario, not a real "
        "race or result."
    )


def _get_or_create_office(db, state: State, scenario_key: str, meta: dict) -> Office:
    office = (
        db.query(Office)
        .filter(
            Office.state_fips == state.fips,
            Office.type == OfficeType.HYPOTHETICAL_MARGIN,
            Office.district == scenario_key,
        )
        .first()
    )
    if office is None:
        office = Office(state_fips=state.fips, type=OfficeType.HYPOTHETICAL_MARGIN, district=scenario_key)
        db.add(office)
        db.flush()
    office.title = f"Hypothetical {meta['party_label']} Victory (51%)"
    office.description = _description(meta["party_label"], meta["target_share"])
    office.official_text = False
    return office


def _get_or_create_race(db, office: Office) -> Race:
    race = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    if race is None:
        race = Race(
            office_id=office.id, election_type=ElectionType.GENERAL, party=None,
            election_date=SENTINEL_ELECTION_DATE, is_runoff=False,
        )
        db.add(race)
        db.flush()
    return race


def _get_or_create_candidates(db, race: Race) -> dict[str, Candidate]:
    candidates = {c.party: c for c in db.query(Candidate).filter(Candidate.race_id == race.id).all()}
    if "REP" not in candidates:
        c = Candidate(race_id=race.id, name="Generic Republican", party="REP", incumbent=False, withdrawn=False)
        db.add(c)
        db.flush()
        candidates["REP"] = c
    if "DEM" not in candidates:
        c = Candidate(race_id=race.id, name="Generic Democrat", party="DEM", incumbent=False, withdrawn=False)
        db.add(c)
        db.flush()
        candidates["DEM"] = c
    return candidates


def _upsert_snapshot(db, race_id: int, candidate_id: int, county_fips: str | None, votes: int, vote_pct: float,
                      winner: bool, timestamp: datetime) -> bool:
    """Returns True if a new row was created, False if an existing one was
    updated in place."""
    existing = (
        db.query(ResultSnapshot)
        .filter(
            ResultSnapshot.race_id == race_id,
            ResultSnapshot.candidate_id == candidate_id,
            ResultSnapshot.county_fips == county_fips,
        )
        .first()
    )
    if existing is None:
        db.add(ResultSnapshot(
            race_id=race_id, county_fips=county_fips, candidate_id=candidate_id,
            votes=votes, vote_pct=vote_pct, pct_reporting=1.0, timestamp=timestamp, is_final=True,
            winner=winner,
        ))
        return True
    existing.votes = votes
    existing.vote_pct = vote_pct
    existing.pct_reporting = 1.0
    existing.timestamp = timestamp
    existing.is_final = True
    existing.winner = winner
    return False


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        states = db.query(State).all()
        timestamp = datetime.now(timezone.utc)

        states_with_data = 0
        states_skipped: list[str] = []
        n_county_snapshots = 0

        for state in states:
            any_scenario_written = False

            for scenario_key, meta in SCENARIO_META.items():
                county_votes = margin_scenario_service.compute_state_scenario(db, state.fips, meta["target_share"])
                if not county_votes:
                    continue
                any_scenario_written = True

                office = _get_or_create_office(db, state, scenario_key, meta)
                race = _get_or_create_race(db, office)
                candidates = _get_or_create_candidates(db, race)

                statewide_rep = sum(rep for rep, dem in county_votes.values())
                statewide_dem = sum(dem for rep, dem in county_votes.values())
                statewide_total = statewide_rep + statewide_dem

                _upsert_snapshot(
                    db, race.id, candidates["REP"].id, None, statewide_rep,
                    statewide_rep / statewide_total, statewide_rep > statewide_dem, timestamp,
                )
                _upsert_snapshot(
                    db, race.id, candidates["DEM"].id, None, statewide_dem,
                    statewide_dem / statewide_total, statewide_dem > statewide_rep, timestamp,
                )

                for county_fips, (rep_votes, dem_votes) in county_votes.items():
                    total = rep_votes + dem_votes
                    created = _upsert_snapshot(
                        db, race.id, candidates["REP"].id, county_fips, rep_votes,
                        rep_votes / total, rep_votes > dem_votes, timestamp,
                    )
                    _upsert_snapshot(
                        db, race.id, candidates["DEM"].id, county_fips, dem_votes,
                        dem_votes / total, dem_votes > rep_votes, timestamp,
                    )
                    if created:
                        n_county_snapshots += 1

            if any_scenario_written:
                states_with_data += 1
            else:
                states_skipped.append(state.abbr)

        db.commit()
        print(f"{states_with_data} states with at least one computed scenario, "
              f"{n_county_snapshots} new county-level snapshot pairs.")
        if states_skipped:
            print(f"{len(states_skipped)} states skipped (no HistoricalCountyResult data yet): "
                  f"{', '.join(sorted(states_skipped))}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
