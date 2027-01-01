"""Pre-election turnout projection for "expected votes left" on a race with
zero votes counted yet (see app/api/routes_map.py's _ballot_preview).

A fundamentally different kind of number from the live-data extrapolation
in routes_map.py's _precinct_ratio_votes_left: this is a real, sourced historical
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
    AlaskaHouseDistrict,
    District,
    ElectionType,
    HistoricalCountyResult,
    HistoricalOfficeType,
    HistoricalTurnout,
    OfficeType,
    PrimaryType,
    Race,
    RegisteredVotersByParty,
    StatePrimaryType,
    STATE_LEGISLATIVE_OFFICE_TYPES,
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
    return _county_result_totals(db, state_fips, office_type, [year]).get(year)


def _county_result_totals(db: Session, state_fips: str, office_type: OfficeType, years: list[int]) -> dict[int, int]:
    """{year: whole-state total} for those of `years` that have county results, in one query."""
    historical_office = _OFFICE_TO_HISTORICAL.get(office_type)
    if historical_office is None:
        return {}
    rows = (
        db.query(HistoricalCountyResult)
        .filter(
            HistoricalCountyResult.state_fips == state_fips,
            HistoricalCountyResult.office_type == historical_office,
            HistoricalCountyResult.year.in_(years),
        )
        .all()
    )
    totals: dict[int, int] = {}
    for r in rows:
        totals[r.year] = totals.get(r.year, 0) + (r.rep_votes or 0) + (r.dem_votes or 0) + (r.other_votes or 0)
    return {year: total for year, total in totals.items() if total > 0}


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


def _house_district_count(db: Session, state_fips: str) -> int | None:
    """Real congressional-district count for a state, from District (loaded
    from the 119th Congress's own real Census cartographic boundaries --
    see that model's docstring). None only if this state's districts
    haven't been loaded yet, so the caller leaves a statewide figure
    unscaled rather than guessing a divisor."""
    n = db.query(District).filter(District.state_fips == state_fips).count()
    return n if n > 0 else None


def _state_house_district_count(db: Session) -> int | None:
    """Real count of Alaska's own 40 State House Districts (see
    AlaskaHouseDistrict's own docstring) -- the same real "divide the
    state's historical total by its real district count" approximation
    _house_district_count backs for HOUSE/HOUSE_SPECIAL, applied to
    OfficeType.STATE_HOUSE races instead. Not state_fips-scoped (unlike
    _house_district_count) since this app only has STATE_HOUSE races for
    Alaska at all right now -- see is_district_race below."""
    n = db.query(AlaskaHouseDistrict).count()
    return n if n > 0 else None


# Only real MIDTERM years are ever tried as a fallback when the preferred
# year has no data for this state/office/party. A presidential year's
# turnout is structurally, substantially higher than a midterm's -- real,
# confirmed example (2026-08-22): Delaware's real 2024 Senate turnout was
# 500,606, vs. its real 2018 midterm Senate turnout of 362,592, a ~38% gap
# -- so falling back to the closest year WITH data, if that year happened
# to be a presidential one, would be a real turnout-pattern mismatch, not
# just a staler comparison. Capped at 2002 (not further) to match
# HistoricalCountyResult's own real sourced range ("2000-present" -- 2000
# itself was a presidential year, so 2002 is the earliest real midterm
# in scope).
_MIDTERM_YEARS = [2022, 2018, 2014, 2010, 2006, 2002]


def _candidate_years(year: int) -> list[int]:
    """`year` first, then every other real midterm year at or before it,
    most-recent-first -- see _MIDTERM_YEARS's own comment for why a
    presidential year is never among these."""
    return [year] + [y for y in _MIDTERM_YEARS if y != year and y <= year]


def _historical_votes(db: Session, race: Race, state_fips: str, years: list[int]) -> int | None:
    """The real historical baseline of the first of `years` that has sourced data for this state/office/party -- None if none has (a
    real, common gap: e.g. Delaware's Senate/Governor seats simply weren't
    up in 2022 at all -- see project_expected_turnout_for_race's own
    caller, which passes every _candidate_years year rather than giving
    up on a single missed year). All the years are read at once."""
    general = race.election_type == ElectionType.GENERAL
    county = _county_result_totals(db, state_fips, race.office.type, years) if general else {}
    if years[0] in county:
        return county[years[0]]
    # PRIMARY: always keyed by the race's own party (None only for a
    # genuine blanket primary) — see module docstring; open vs. closed
    # never changes which historical row is the right match.
    turnout: dict[int, int | None] = {}
    for row in (db.query(HistoricalTurnout)
                .filter(HistoricalTurnout.state_fips == state_fips,
                        HistoricalTurnout.election_type == (ElectionType.GENERAL if general else ElectionType.PRIMARY),
                        HistoricalTurnout.year.in_(years), HistoricalTurnout.party == (None if general else race.party))
                .order_by(HistoricalTurnout.id).all()):
        turnout.setdefault(row.year, row.turnout_votes)
    for year in years:
        votes = county.get(year)
        if votes is None:
            votes = turnout.get(year)
        if votes is not None:
            return votes
    return None


def project_expected_turnout_for_race(db: Session, race: Race, year: int = 2022) -> int | None:
    """Orchestrator: does the real DB fetches, then calls the pure function above.

    `year` is the FIRST (most preferred) real midterm year to try. If this
    exact state/office/party has no sourced data for it, this walks
    backward through every other real midterm year in _MIDTERM_YEARS
    looking for one that does (see _candidate_years), rather than giving
    up outright -- never a presidential year, see _MIDTERM_YEARS's own
    comment for why that specific substitution would be a real mismatch,
    not just a staler comparison.

    Every real historical-data table this queries (HistoricalTurnout,
    HistoricalCountyResult) is sourced/scoped at the STATE level, not per
    congressional district -- so for a real per-district race (House or
    House Special), the raw fetched figure is the whole state's historical
    total, not this one district's own share (a real, confirmed bug this
    guards, 2026-08-22: a House district's "expected votes" showed the
    entire state's turnout). Congressional districts within a state are
    constitutionally required to be nearly equal in population ("one
    person, one vote"), so dividing the state total by the state's real
    district count is a real, disclosed, population-grounded approximation
    of this one district's own expected turnout -- not a guess -- and is
    exact (divides by 1, a no-op) for an at-large state where the district
    genuinely IS the whole state.
    """
    # These historical tables contain whole-state totals, not native
    # legislative-district turnout. Do not give one district the state's
    # entire electorate or allocate it from a statewide result.
    if race.office.type in STATE_LEGISLATIVE_OFFICE_TYPES:
        return None
    state_fips = race.office.state_fips
    # BALLOT_MEASURE/HYPOTHETICAL_MARGIN also populate Office.district, but
    # with an unrelated identifier (a measure name / scenario key), not a
    # real congressional/legislative district -- only HOUSE/HOUSE_SPECIAL
    # (congressional) and STATE_HOUSE (Alaska's own real 40 State House
    # Districts, same equal-population reasoning as a congressional
    # district -- see AlaskaHouseDistrict's own docstring) are ever
    # actually district-apportioned here.
    is_district_race = race.office.type in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL, OfficeType.STATE_HOUSE)

    historical_votes = _historical_votes(db, race, state_fips, _candidate_years(year))
    if historical_votes is None:
        return None

    if race.election_type == ElectionType.GENERAL:
        result = historical_votes  # no eligibility cap for general elections
    else:
        primary_type_row = fetch_primary_type(db, state_fips)
        primary_type = primary_type_row.primary_type if primary_type_row else None

        registered_voters = None
        if primary_type in (PrimaryType.CLOSED, PrimaryType.SEMI_CLOSED) and race.party:
            reg_row = fetch_registered_voters(db, state_fips, race.party)
            registered_voters = reg_row.registered_count if reg_row else None

        result = project_expected_turnout(race.election_type, historical_votes, registered_voters, primary_type)

    if result is None or not is_district_race:
        return result
    if race.office.type == OfficeType.STATE_HOUSE:
        district_count = _state_house_district_count(db)
    else:
        district_count = _house_district_count(db, state_fips)
    if district_count is None or district_count <= 1:
        return result
    return round(result / district_count)
