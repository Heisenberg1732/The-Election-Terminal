from app.models.election import ElectionType, HistoricalCountyResult, HistoricalOfficeType, OfficeType, PrimaryType
from app.services import turnout_service


# ---------- project_expected_turnout (pure) ----------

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
