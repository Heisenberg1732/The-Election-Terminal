from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import (
    District,
    ElectionType,
    HistoricalCountyResult,
    HistoricalOfficeType,
    HistoricalTurnout,
    Office,
    OfficeType,
    PrimaryType,
    Race,
    State,
)
from app.services import turnout_service


# ---------- project_expected_turnout (pure) ----------

def test_legislative_district_never_inherits_whole_state_turnout():
    for kind in (OfficeType.STATE_LEG_LOWER,OfficeType.STATE_LEG_UPPER):
        race=Race(election_type=ElectionType.GENERAL)
        race.office=Office(type=kind,state_fips='48',district='001')
        assert turnout_service.project_expected_turnout_for_race(None,race) is None

def test_general_projection_returns_historical_votes_as_is():
    result = turnout_service.project_expected_turnout(
        ElectionType.GENERAL, historical_votes=500_000, registered_voters=None, primary_type=None,
    )
    assert result == 500_000


def test_general_projection_none_when_no_historical_data():
    result = turnout_service.project_expected_turnout(
        ElectionType.GENERAL, historical_votes=None, registered_voters=1_000_000, primary_type=None,
    )
    assert result is None


def test_primary_projection_open_state_uses_historical_votes_uncapped():
    # Even if a registered-voters figure happens to be present, OPEN never caps.
    result = turnout_service.project_expected_turnout(
        ElectionType.PRIMARY, historical_votes=200_000, registered_voters=50_000, primary_type=PrimaryType.OPEN,
    )
    assert result == 200_000


def test_primary_projection_blanket_state_uses_historical_votes_uncapped():
    result = turnout_service.project_expected_turnout(
        ElectionType.PRIMARY, historical_votes=200_000, registered_voters=50_000, primary_type=PrimaryType.BLANKET,
    )
    assert result == 200_000


def test_primary_projection_closed_state_capped_by_registered_voters():
    result = turnout_service.project_expected_turnout(
        ElectionType.PRIMARY, historical_votes=200_000, registered_voters=150_000, primary_type=PrimaryType.CLOSED,
    )
    assert result == 150_000


def test_primary_projection_semi_closed_state_capped_by_registered_voters():
    result = turnout_service.project_expected_turnout(
        ElectionType.PRIMARY, historical_votes=200_000, registered_voters=120_000, primary_type=PrimaryType.SEMI_CLOSED,
    )
    assert result == 120_000


def test_primary_projection_cap_never_raises_a_lower_estimate():
    result = turnout_service.project_expected_turnout(
        ElectionType.PRIMARY, historical_votes=80_000, registered_voters=150_000, primary_type=PrimaryType.CLOSED,
    )
    assert result == 80_000


def test_primary_projection_closed_without_registered_data_is_uncapped():
    # Registered-voters data isn't sourced for every closed state yet — that's
    # a disclosed gap, not a reason to withhold the historical-based estimate.
    result = turnout_service.project_expected_turnout(
        ElectionType.PRIMARY, historical_votes=200_000, registered_voters=None, primary_type=PrimaryType.CLOSED,
    )
    assert result == 200_000


def test_primary_projection_none_without_historical_data_even_with_registered_data():
    # Registered-voter count alone is never used as the estimate's basis.
    result = turnout_service.project_expected_turnout(
        ElectionType.PRIMARY, historical_votes=None, registered_voters=150_000, primary_type=PrimaryType.CLOSED,
    )
    assert result is None


def test_primary_projection_unknown_primary_type_is_uncapped():
    result = turnout_service.project_expected_turnout(
        ElectionType.PRIMARY, historical_votes=200_000, registered_voters=50_000, primary_type=None,
    )
    assert result == 200_000


# ---------- fetch_general_turnout_from_county_results ----------

def _hcr(office_type, year, state_fips="13", county_fips="13001", rep=0, dem=0, other=0):
    return HistoricalCountyResult(
        state_fips=state_fips, county_fips=county_fips, office_type=office_type,
        year=year, race_label="", rep_votes=rep, dem_votes=dem, other_votes=other,
        source_url="https://example.com",
    )


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, rows):
        self._rows = rows

    def query(self, model):
        return _FakeQuery(self._rows)


def test_general_turnout_from_county_results_sums_state_total():
    rows = [
        _hcr(HistoricalOfficeType.GOVERNOR, 2022, county_fips="13001", rep=1000, dem=800, other=50),
        _hcr(HistoricalOfficeType.GOVERNOR, 2022, county_fips="13002", rep=2000, dem=1700, other=25),
    ]
    db = _FakeSession(rows)
    total = turnout_service.fetch_general_turnout_from_county_results(db, "13", OfficeType.GOVERNOR, 2022)
    assert total == (1000 + 800 + 50 + 2000 + 1700 + 25)


def test_general_turnout_from_county_results_none_when_no_rows():
    db = _FakeSession([])
    total = turnout_service.fetch_general_turnout_from_county_results(db, "13", OfficeType.GOVERNOR, 2022)
    assert total is None


def test_general_turnout_from_county_results_none_for_unsupported_office_type():
    # HistoricalCountyResult only ever has PRESIDENT/SENATE/GOVERNOR rows —
    # never queried (and never guessed) for e.g. HOUSE.
    db = _FakeSession([_hcr(HistoricalOfficeType.GOVERNOR, 2022, rep=100, dem=100)])
    total = turnout_service.fetch_general_turnout_from_county_results(db, "13", OfficeType.HOUSE, 2022)
    assert total is None


# ---------- project_expected_turnout_for_race: district apportionment ----------
#
# Real regression this guards (2026-08-22): every real historical-data table
# (HistoricalTurnout, HistoricalCountyResult) is sourced/scoped at the STATE
# level, not per congressional district -- so a House district's own
# "expected votes" projection was silently returning the WHOLE STATE's
# historical turnout, identical to what a real statewide Senate/Governor
# race in the same state would show. Districts within a state are
# constitutionally required to be nearly equal in population, so dividing
# by the state's real district count (District, from the 119th Congress's
# real Census boundaries) is the fix -- exact (a no-op) for an at-large
# state where the district genuinely IS the whole state.

def _make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _state_with_districts(db, fips, abbr, num_districts):
    db.add(State(fips=fips, name=abbr, abbr=abbr, timezone_ids="America/New_York"))
    for i in range(num_districts):
        n = f"{i + 1:02d}"
        db.add(District(fips=f"{fips}{n}", state_fips=fips, district_number=n, name=f"{abbr}-{n}", is_at_large=(num_districts == 1)))
    db.commit()


def _office(db, state_fips, office_type, district=None):
    o = Office(type=office_type, state_fips=state_fips, district=district, is_key_race=False)
    db.add(o)
    db.commit()
    return o


def _general_race(db, office):
    r = Race(office_id=office.id, election_type=ElectionType.GENERAL, party=None, election_date=date(2026, 11, 3))
    db.add(r)
    db.commit()
    return r


def test_house_general_projection_is_apportioned_by_real_district_count():
    db = _make_db()
    _state_with_districts(db, "13", "GA", num_districts=14)  # real GA: 14 districts
    db.add(HistoricalTurnout(
        state_fips="13", election_type=ElectionType.GENERAL, year=2022, party=None,
        turnout_votes=3_900_000, source_url="https://example.com",
    ))
    db.commit()

    senate_office = _office(db, "13", OfficeType.SENATE)
    senate_race = _general_race(db, senate_office)
    house_office = _office(db, "13", OfficeType.HOUSE, district="05")
    house_race = _general_race(db, house_office)

    senate_result = turnout_service.project_expected_turnout_for_race(db, senate_race, year=2022)
    house_result = turnout_service.project_expected_turnout_for_race(db, house_race, year=2022)

    assert senate_result == 3_900_000  # statewide race: unscaled, real regression this guards
    assert house_result == round(3_900_000 / 14)  # one district's real population-grounded share
    assert house_result != senate_result


def test_house_special_projection_is_also_apportioned():
    db = _make_db()
    _state_with_districts(db, "06", "CA", num_districts=52)
    db.add(HistoricalTurnout(
        state_fips="06", election_type=ElectionType.GENERAL, year=2022, party=None,
        turnout_votes=10_400_000, source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "06", OfficeType.HOUSE_SPECIAL, district="14")
    race = _general_race(db, office)

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result == round(10_400_000 / 52)


def test_at_large_house_district_is_unscaled():
    # A single-district state -- the district genuinely IS the whole state,
    # so dividing by 1 must be a real no-op, not a guessed reduction.
    db = _make_db()
    _state_with_districts(db, "56", "WY", num_districts=1)
    db.add(HistoricalTurnout(
        state_fips="56", election_type=ElectionType.GENERAL, year=2022, party=None,
        turnout_votes=240_000, source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "56", OfficeType.HOUSE, district="00")
    race = _general_race(db, office)

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result == 240_000


def test_house_projection_unscaled_when_district_data_not_loaded_yet():
    # No District rows loaded for this state at all -- leaves the statewide
    # figure as-is rather than guessing a divisor (never silently divide by
    # a fabricated count).
    db = _make_db()
    db.add(State(fips="72", name="PR", abbr="PR", timezone_ids="America/Puerto_Rico"))
    db.add(HistoricalTurnout(
        state_fips="72", election_type=ElectionType.GENERAL, year=2022, party=None,
        turnout_votes=500_000, source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "72", OfficeType.HOUSE, district="01")
    race = _general_race(db, office)

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result == 500_000


def test_ballot_measure_district_field_never_triggers_apportionment():
    # BALLOT_MEASURE/HYPOTHETICAL_MARGIN also populate Office.district, but
    # with an unrelated identifier (a measure name / scenario key), never a
    # real congressional district -- must never get divided by district
    # count just because the field happens to be non-null.
    db = _make_db()
    _state_with_districts(db, "41", "OR", num_districts=6)
    db.add(HistoricalTurnout(
        state_fips="41", election_type=ElectionType.GENERAL, year=2022, party=None,
        turnout_votes=2_100_000, source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "41", OfficeType.BALLOT_MEASURE, district="Referendum 120")
    race = _general_race(db, office)

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result == 2_100_000


# ---------- project_expected_turnout_for_race: midterm-year fallback ----------
#
# Real regression this guards (2026-08-22): Delaware's Senate/Governor
# seats simply weren't up in 2022 -- the hardcoded single year=2022 lookup
# found nothing even though real, sourced Senate turnout data exists for
# other years, including a real 2018 midterm (362,592 votes) and a real
# 2024 presidential year (500,606 votes). Falling back to "the closest
# year with data" would have picked 2024 -- a real, structural turnout-
# pattern mismatch (presidential years draw substantially more voters than
# midterms), not just a staler comparison -- so the fallback must only
# ever walk through OTHER real midterm years, never a presidential one.

def test_falls_back_to_an_older_real_midterm_when_the_preferred_year_is_missing():
    db = _make_db()
    _state_with_districts(db, "10", "DE", num_districts=1)
    db.add(HistoricalCountyResult(
        state_fips="10", county_fips="10001", source_county_fips="10001", office_type=HistoricalOfficeType.SENATE,
        year=2018, race_label="", rep_votes=180000, dem_votes=182000, other_votes=592,
        source_url="https://example.com",
    ))
    db.add(HistoricalCountyResult(
        state_fips="10", county_fips="10001", source_county_fips="10001", office_type=HistoricalOfficeType.SENATE,
        year=2024, race_label="", rep_votes=240000, dem_votes=260000, other_votes=606,
        source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "10", OfficeType.SENATE)
    race = _general_race(db, office)

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result == 180000 + 182000 + 592  # the real 2018 midterm total
    assert result != 240000 + 260000 + 606  # never the real 2024 presidential total


def test_never_falls_back_to_a_presidential_year_even_as_a_last_resort():
    # Only a presidential year has any data at all -- must return None,
    # not silently substitute a turnout-pattern-mismatched number.
    db = _make_db()
    _state_with_districts(db, "10", "DE", num_districts=1)
    db.add(HistoricalCountyResult(
        state_fips="10", county_fips="10001", source_county_fips="10001", office_type=HistoricalOfficeType.SENATE,
        year=2024, race_label="", rep_votes=240000, dem_votes=260000, other_votes=606,
        source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "10", OfficeType.SENATE)
    race = _general_race(db, office)

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result is None


def test_falls_back_across_multiple_missing_midterms_to_the_next_real_one():
    db = _make_db()
    _state_with_districts(db, "10", "DE", num_districts=1)
    db.add(HistoricalCountyResult(
        state_fips="10", county_fips="10001", source_county_fips="10001", office_type=HistoricalOfficeType.SENATE,
        year=2010, race_label="", rep_votes=150000, dem_votes=155000, other_votes=100,
        source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "10", OfficeType.SENATE)
    race = _general_race(db, office)

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result == 150000 + 155000 + 100


def test_primary_turnout_also_falls_back_to_an_older_real_midterm():
    db = _make_db()
    _state_with_districts(db, "10", "DE", num_districts=1)
    db.add(HistoricalTurnout(
        state_fips="10", election_type=ElectionType.PRIMARY, year=2018, party="REP",
        turnout_votes=45000, source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "10", OfficeType.SENATE)
    race = Race(office_id=office.id, election_type=ElectionType.PRIMARY, party="REP", election_date=date(2026, 9, 15))
    db.add(race)
    db.commit()

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result == 45000


def test_preferred_year_used_directly_when_it_actually_has_data():
    # The common case -- no fallback needed, and the real 2022 figure must
    # never be silently overridden by an older midterm that also exists.
    db = _make_db()
    _state_with_districts(db, "10", "DE", num_districts=1)
    db.add(HistoricalCountyResult(
        state_fips="10", county_fips="10001", source_county_fips="10001", office_type=HistoricalOfficeType.SENATE,
        year=2018, race_label="", rep_votes=180000, dem_votes=182000, other_votes=592,
        source_url="https://example.com",
    ))
    db.add(HistoricalCountyResult(
        state_fips="10", county_fips="10001", source_county_fips="10001", office_type=HistoricalOfficeType.SENATE,
        year=2022, race_label="", rep_votes=200000, dem_votes=205000, other_votes=700,
        source_url="https://example.com",
    ))
    db.commit()
    office = _office(db, "10", OfficeType.SENATE)
    race = _general_race(db, office)

    result = turnout_service.project_expected_turnout_for_race(db, race, year=2022)

    assert result == 200000 + 205000 + 700
