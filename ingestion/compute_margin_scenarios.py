"""Computes and writes the two Margin Map hypothetical scenarios for every
state — "Hypothetical Republican Victory" and "Hypothetical Democratic
Victory," each a generic-R-vs-generic-D race decided by exactly 51%-49% —
from real HistoricalCountyResult and CountyVoterRegistration rows via
app/services/margin_scenario_service.

The current published model is compute_close_state_scenario: a fixed-turnout
odds shift, with no historical swing buffer or inferred independent-voter
conversions. Compatibility detail rows contain zero added turnout and NULL
conversion counts. The original lever-based descriptions below remain only
for callers that explicitly supply a legacy scenario.

Unlike every other ingestion script here, this one is NOT CSV-driven: it
reads already-loaded rows straight from the DB, computes, and writes
directly. Reuses the exact Office/Race/Candidate/ResultSnapshot pattern
ingestion/load_ballot_measures.py established (one Office(type=...,
district=<scenario key>, title=..., description=...) + one Race(GENERAL) +
two Candidate rows + statewide/county ResultSnapshot rows) — so the whole
existing county-choropleth/race-results/county-detail pipeline needs zero
changes; "Generic Republican"/"Generic Democrat" reuse the app's real
REP/DEM colors directly. Additionally writes one MarginScenarioCountyDetail
row per county — the real turnout-votes-needed/independents-needed/
independents-available breakdown behind that county's share of the swing
(see margin_scenario_service's own module docstring), surfaced in the
frontend tooltip and the statewide results panel.

Idempotent re-run by design: as HistoricalCountyResult/CountyVoterRegistration
data is refreshed, re-running this script recomputes and updates every
state's scenario rows in place, no re-architecture needed. A state with no
usable data yet is simply skipped — no Office/Race is created until there's
real data to back it, per CLAUDE.md's no-fabrication rule.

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
    Candidate, ElectionType, MarginScenarioCountyDetail, Office, OfficeType, Race, ResultSnapshot, State,
)
from app.services import margin_scenario_service

# A fixed sentinel, deliberately never "today" — see module docstring.
SENTINEL_ELECTION_DATE = date(2000, 1, 1)

SCENARIO_META = {
    "GOP_51": {"party_label": "Republican", "target_share": margin_scenario_service.SCENARIOS["GOP_51"]},
    "DEM_51": {"party_label": "Democratic", "target_share": margin_scenario_service.SCENARIOS["DEM_51"]},
}


def _fmt_count(n: int) -> str:
    return f"{n:,}"


def _description(party_label: str, target_share: float, scenario: dict) -> str:
    if scenario.get("method") == "fixed_turnout_odds_swing":
        turnout_source = "the state's own 2022/2024 turnout ratio" if scenario["used_own_turnout_data"] else "the median 2022/2024 turnout ratio from states with both cycles loaded"
        baseline = "Alaska's 2024 presidential district results (2022 is used for turnout, not its non-comparable party ratios)" if scenario.get("uses_ak_presidential_baseline") else "the loaded 2024 presidential and, where available, 2022 Senate/Governor results"
        return (
            f"{margin_scenario_service.EXACT_MODEL_PREFIX} a generic {party_label} victory at 51% of the modeled two-party vote (49% for the other party), "
            f"within whole-vote rounding. Geographic patterns use {baseline}. "
            f"Turnout is fixed in both scenarios, scaled from 2024 using {turnout_source}. "
            "A common shift in party vote odds preserves geographic differences and keeps shares bounded. "
            "No extra historical-swing buffer, new turnout, or estimated independent-voter conversions are added. "
            "Only units with matched source data are included. Alaska uses State House reporting districts. "
            "This is an illustrative narrow-win scenario, not a forecast, observed result, or unique minimum winning distribution."
        )
    pct = round(target_share * 100) if party_label == "Republican" else round((1 - target_share) * 100)
    turnout_needed = scenario["state_turnout_needed"]
    indep_needed = scenario["state_independents_needed"]
    indep_available = scenario["state_independents_available"]
    indep_label = "independents" if scenario["used_estimated_independents"] else "registered independents"
    is_defection = scenario["is_worst_case_defection"]
    reached_target = scenario["reached_worst_case_target"]

    # The real ACTUAL resulting share, not just the nominal target -- lets
    # the opening sentence disclose the true number even on the rare
    # state where the independent pool can't fully trim a real blowout
    # down to the target (see reached_target below).
    statewide_rep = sum(rep for rep, dem in scenario["county_votes"].values())
    statewide_dem = sum(dem for rep, dem in scenario["county_votes"].values())
    statewide_total = statewide_rep + statewide_dem
    party_votes = statewide_rep if party_label == "Republican" else statewide_dem
    actual_pct = round(party_votes / statewide_total * 100, 2) if statewide_total else pct

    if is_defection:
        defected = -indep_needed if indep_needed else 0
        if defected > 0 and reached_target:
            pct_indep = round(defected / indep_available * 100) if indep_available else 0
            lever_text = (
                f"{_fmt_count(defected)} {indep_label} ({pct_indep}% of the real {indep_label} pool) who would "
                f"otherwise back the {party_label} candidate instead swing to the other side here, trimming "
                f"what's actually a more comfortable real lead down to this bare, fragile {actual_pct}% margin"
            )
        elif defected > 0:
            lever_text = (
                f"even with every one of the real {_fmt_count(indep_available)} {indep_label} available here "
                f"swinging away from the {party_label} candidate, the real remaining partisan base still clears "
                f"{actual_pct}% — a bare {pct}% floor isn't realistically reachable through independent "
                "defection alone in this state, so this real (higher) floor is shown instead"
            )
        else:
            lever_text = (
                f"left at the {party_label} candidate's real recent share unchanged — this state has no sourced "
                "independent-registration pool to model a worst-case defection from at all"
            )
    elif indep_available is None:
        lever_text = (
            f"closed entirely by additional {party_label} turnout — this state has no sourced county-level "
            "voter-registration total to model a conversion lever from at all"
        )
    elif indep_needed and turnout_needed:
        pct_indep = round(indep_needed / indep_available * 100) if indep_available else 0
        lever_text = (
            f"closed by converting all {_fmt_count(indep_available)} {indep_label} "
            f"({pct_indep}% needed, all of them) plus {_fmt_count(turnout_needed)} additional {party_label} turnout votes"
        )
    elif indep_needed:
        pct_indep = round(indep_needed / indep_available * 100) if indep_available else 0
        lever_text = f"closed by converting {_fmt_count(indep_needed)} {indep_label} ({pct_indep}% of the {indep_label} pool)"
    else:
        lever_text = f"already met — the {party_label} candidate's real recent share alone clears {pct}%, no turnout or conversion needed"

    turnout_text = (
        "this state's own real 2022 midterm turnout relative to its 2024 presidential turnout"
        if scenario["used_own_turnout_data"]
        else "the real national-average midterm-vs-presidential turnout ratio (this state's own 2022 county data "
             "isn't sourced yet)"
    )
    if scenario["used_own_swing_data"]:
        swing_text = "this state's own real observed swing between the 2022 midterm and 2024 presidential electorate"
    elif scenario["swing_outlier_excluded"]:
        swing_text = (
            "the real national-median swing between those two cycles (this state's own real swing was a "
            "statistical outlier against every other state's own same real figure, likely reflecting a "
            "structurally different race type in one of its two cycles -- e.g. ranked-choice/top-four voting -- "
            "not a comparable two-party swing, so it wasn't used directly)"
        )
    else:
        swing_text = "the real national-median swing between those two cycles (this state's own isn't sourced yet)"
    swing_pts = round(scenario["swing_buffer"] * 100, 2)
    indep_disclosure = (
        " Where a county's own party-registration breakdown isn't sourced, its independent figure is a "
        "disclosed estimate (that county's own real total registered voters times the real national-average "
        "independent share), not a guessed number." if scenario["used_estimated_independents"] else ""
    )
    # ALWAYS the true modeled result (matching the vote totals shown in
    # the results panel exactly), never the bare nominal 51%/49% target on
    # its own -- the buffer in step 3a already means the real modeled
    # result normally lands a little above the bare target, and the
    # unreachable-floor case (reached_target False) lands well above it;
    # stating the bare target here instead would silently disagree with
    # the actual numbers shown right next to this text.
    headline_pct = actual_pct

    return (
        f"Modeled scenario: the WORST CASE, bare-margin version of a generic {party_label} victory here — a "
        f"generic {party_label} candidate wins this state's statewide two-party vote with {headline_pct}%, based "
        f"on real county-level results from the last presidential election (2024) and the last midterm cycle "
        f"(2022 Senate/Governor). Turnout is not assumed to match 2024's presidential level — it's scaled down "
        f"using {turnout_text} (a real midterm electorate is smaller than a presidential one). The bare {pct}% "
        f"target itself is padded by half of a real observed swing ({swing_pts} points, from {swing_text}) so the "
        f"scenario doesn't assume independents/persuadable voters only move one direction -- {headline_pct}% is "
        f"that padded target, not the bare {pct}%. Rather than stopping once {pct}% is cleared, this scenario "
        f"models the worst realistic case for {party_label}: {lever_text}. "
        f"{indep_disclosure}County-by-county distribution allocates each lever by each county's own real recent "
        f"votes for the winning side and each county's own {indep_label} count respectively. This is a modeled "
        "scenario, not a real race or result."
    )


def _get_or_create_office(db, state: State, scenario_key: str, meta: dict, scenario: dict) -> Office:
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
    office.description = _description(meta["party_label"], meta["target_share"], scenario)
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


def _upsert_county_detail(db, office_id: int, county_fips: str, turnout_needed: int,
                           independents_needed: int | None, independents_available: int | None) -> bool:
    """Returns True if a new row was created, False if an existing one was
    updated in place."""
    existing = (
        db.query(MarginScenarioCountyDetail)
        .filter(
            MarginScenarioCountyDetail.office_id == office_id,
            MarginScenarioCountyDetail.county_fips == county_fips,
        )
        .first()
    )
    if existing is None:
        db.add(MarginScenarioCountyDetail(
            office_id=office_id, county_fips=county_fips, turnout_votes_needed=turnout_needed,
            independents_needed=independents_needed, independents_available=independents_available,
        ))
        return True
    existing.turnout_votes_needed = turnout_needed
    existing.independents_needed = independents_needed
    existing.independents_available = independents_available
    return False


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        states = db.query(State).all()
        timestamp = datetime.now(timezone.utc)

        # Computed ONCE here (a full-table query each) rather than once per
        # state inside compute_state_scenario -- see that function's own
        # docstring for why passing a shared national_fallbacks in matters
        # for a 51-state loop.
        national_fallbacks = margin_scenario_service.compute_national_fallbacks(
            margin_scenario_service.fetch_all_historical_rows(db),
            margin_scenario_service.fetch_all_voter_registration_rows(db),
        )
        print(
            f"Real national fallbacks this run: midterm/presidential turnout ratio="
            f"{national_fallbacks['midterm_turnout_ratio']:.3f}, swing="
            f"{national_fallbacks['swing']*100:.2f}pts, independent share="
            f"{national_fallbacks['independent_share']*100:.2f}%"
        )

        states_with_data = 0
        states_skipped: list[str] = []
        n_county_snapshots = 0
        n_county_details = 0

        for state in states:
            any_scenario_written = False

            for scenario_key, meta in SCENARIO_META.items():
                scenario = margin_scenario_service.compute_close_state_scenario(
                    db, state.fips, meta["target_share"], national_fallbacks,
                )
                if not scenario:
                    continue
                any_scenario_written = True
                county_votes = scenario["county_votes"]

                office = _get_or_create_office(db, state, scenario_key, meta, scenario)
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

                    created_detail = _upsert_county_detail(
                        db, office.id, county_fips,
                        scenario["county_turnout_needed"][county_fips],
                        scenario["county_independents_needed"][county_fips],
                        scenario["county_independents_available"][county_fips],
                    )
                    if created_detail:
                        n_county_details += 1

            if any_scenario_written:
                states_with_data += 1
            else:
                states_skipped.append(state.abbr)

        db.commit()
        print(f"{states_with_data} states with at least one computed scenario, "
              f"{n_county_snapshots} new county-level snapshot pairs, "
              f"{n_county_details} new county-level turnout/conversion detail rows.")
        if states_skipped:
            print(f"{len(states_skipped)} states skipped (no usable HistoricalCountyResult data yet): "
                  f"{', '.join(sorted(states_skipped))}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
