"""Pre-election turnout projection for "expected votes left" on a race with
zero votes counted yet (see app/api/routes_map.py's _ballot_preview).

A fundamentally different kind of number from the live-data extrapolation
in routes_map.py's _expected_votes_left: this is a real, sourced historical
*baseline*, not derived from any vote actually cast in the race being
shown. Never fabricated — every input is a real, cited row (HistoricalTurnout,
HistoricalCountyResult, RegisteredVotersByParty); a state/race with no
matching data returns None, not a guess.

Same DB-fetch / pure-compute split as margin_scenario_service.py: fetch_*
functions touch the DB, project_expected_turnout is pure and unit-testable
with plain values, no DB needed.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.election import (
    ElectionType,
    HistoricalCountyResult,
    HistoricalOfficeType,
    HistoricalTurnout,
    OfficeType,
    PrimaryType,
    Race,
    RegisteredVotersByParty,
    StatePrimaryType,
)

# The only two OfficeTypes HistoricalCountyResult's Senate/Governor rows can
# stand in for — every other office (House, statewide non-Senate/Governor)
# always falls through to a fresh HistoricalTurnout row (or None).
_OFFICE_TO_HISTORICAL = {
    OfficeType.SENATE: HistoricalOfficeType.SENATE,
    OfficeType.GOVERNOR: HistoricalOfficeType.GOVERNOR,
}


def fetch_general_turnout_from_county_results(
    db: Session, state_fips: str, office_type: OfficeType, year: int
) -> int | None:
    """Sum real, already-sourced HistoricalCountyResult rows (loaded for
    Margin Maps) into a whole-state general-election turnout total — reuses
    data this app already has instead of re-researching it. Not restricted
    to matched counties (county_fips non-null) the way margin_scenario_
    service's per-county baseline is; the state TOTAL is what's needed
    here, so unmatched-county rows still count toward it.
    """
    historical_office = _OFFICE_TO_HISTORICAL.get(office_type)
    if historical_office is None:
        return None
    rows = (
        db.query(HistoricalCountyResult)
        .filter(
            HistoricalCountyResult.state_fips == state_fips,
            HistoricalCountyResult.office_type == historical_office,
            HistoricalCountyResult.year == year,
        )
        .all()
    )
    if not rows:
        return None
    total = sum((r.rep_votes or 0) + (r.dem_votes or 0) + (r.other_votes or 0) for r in rows)
    return total if total > 0 else None


def fetch_historical_turnout(
    db: Session, state_fips: str, election_type: ElectionType, year: int, party: str | None = None
) -> HistoricalTurnout | None:
    return (
        db.query(HistoricalTurnout)
        .filter(
            HistoricalTurnout.state_fips == state_fips,
            HistoricalTurnout.election_type == election_type,
            HistoricalTurnout.year == year,
            HistoricalTurnout.party == party,
        )
        .first()
    )


def fetch_primary_type(db: Session, state_fips: str) -> StatePrimaryType | None:
    return db.query(StatePrimaryType).filter(StatePrimaryType.state_fips == state_fips).first()


def fetch_registered_voters(db: Session, state_fips: str, party: str) -> RegisteredVotersByParty | None:
    return (
        db.query(RegisteredVotersByParty)
        .filter(RegisteredVotersByParty.state_fips == state_fips, RegisteredVotersByParty.party == party)
        .first()
    )


def project_expected_turnout(
    election_type: ElectionType,
    historical_votes: int | None,
    registered_voters: int | None,
    primary_type: PrimaryType | None,
) -> int | None:
    """Pure — unit-testable without a DB, mirrors tests/test_calendar_service.py's style.

    A race's matching historical row is always the real, party-specific
    figure (fetched by the caller using race.party) — primary_type never
    changes *which* historical number this is, only whether it additionally
    gets capped by real registered-voter counts. Registered-voter size is
    never used as the estimate's basis by itself (most eligible voters
    don't vote in any given primary) — only as a real upper bound.
    """
    if historical_votes is None:
        return None
    if (
        election_type == ElectionType.PRIMARY
        and primary_type in (PrimaryType.CLOSED, PrimaryType.SEMI_CLOSED)
        and registered_voters is not None
    ):
        return min(historical_votes, registered_voters)
    return historical_votes


def project_expected_turnout_for_race(db: Session, race: Race, year: int = 2022) -> int | None:
    """Orchestrator: does the real DB fetches, then calls the pure function above."""
    state_fips = race.office.state_fips

    if race.election_type == ElectionType.GENERAL:
        historical_votes = fetch_general_turnout_from_county_results(db, state_fips, race.office.type, year)
        if historical_votes is None:
            row = fetch_historical_turnout(db, state_fips, ElectionType.GENERAL, year, party=None)
            historical_votes = row.turnout_votes if row else None
        return historical_votes  # no eligibility cap for general elections

    # PRIMARY: always keyed by the race's own party (None only for a
    # genuine blanket primary) — see module docstring; open vs. closed
    # never changes which historical row is the right match.
    row = fetch_historical_turnout(db, state_fips, ElectionType.PRIMARY, year, party=race.party)
    historical_votes = row.turnout_votes if row else None
    if historical_votes is None:
        return None

    primary_type_row = fetch_primary_type(db, state_fips)
    primary_type = primary_type_row.primary_type if primary_type_row else None

    registered_voters = None
    if primary_type in (PrimaryType.CLOSED, PrimaryType.SEMI_CLOSED) and race.party:
        reg_row = fetch_registered_voters(db, state_fips, race.party)
        registered_voters = reg_row.registered_count if reg_row else None

    return project_expected_turnout(race.election_type, historical_votes, registered_voters, primary_type)
