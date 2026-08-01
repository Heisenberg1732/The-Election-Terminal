from datetime import datetime, timezone

from app.models.election import ElectionType, Office, OfficeType, Race, RaceStatus
from app.services import calendar_service
from tests.fixtures.kentucky import ELECTION_DATE, KY_POLL_CLOSES


def _ky_senate_race(status=RaceStatus.UPCOMING) -> Race:
    office = Office(state_fips="21", type=OfficeType.SENATE, district=None)
    race = Race(
        office_id=None,
        election_type=ElectionType.GENERAL,
        party=None,
        election_date=ELECTION_DATE,
        status=status,
    )
    race.office = office  # relationship assignment works without a DB session
    return race


def test_all_polls_closed_requires_latest_region():
    # Eastern KY closes 18:00 ET = 23:00 UTC. Western (Central) KY closes 18:00 CT = 00:00 UTC next day.
    # Central closes *later* in absolute UTC terms despite both being "6pm local".
    just_after_eastern_close = datetime(2026, 11, 3, 23, 30, tzinfo=timezone.utc)
    assert not calendar_service.all_polls_closed(ELECTION_DATE, KY_POLL_CLOSES, just_after_eastern_close)

    after_both_close = datetime(2026, 11, 4, 0, 30, tzinfo=timezone.utc)
    assert calendar_service.all_polls_closed(ELECTION_DATE, KY_POLL_CLOSES, after_both_close)


def test_any_polls_closed_true_after_earliest_region():
    just_after_eastern_close = datetime(2026, 11, 3, 23, 30, tzinfo=timezone.utc)
    assert calendar_service.any_polls_closed(ELECTION_DATE, KY_POLL_CLOSES, just_after_eastern_close)


def test_no_poll_close_data_never_reports_closed():
    now = datetime(2099, 1, 1, tzinfo=timezone.utc)
    assert not calendar_service.all_polls_closed(ELECTION_DATE, [], now)
    assert not calendar_service.any_polls_closed(ELECTION_DATE, [], now)


def test_effective_status_upcoming_before_close():
    race = _ky_senate_race(status=RaceStatus.UPCOMING)
    before_close = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
    assert calendar_service.effective_status(race, KY_POLL_CLOSES, before_close) == RaceStatus.UPCOMING


def test_effective_status_live_once_any_region_closes_even_with_no_results():
    # Stored status still says UPCOMING (e.g. a feed outage never updated it),
    # but polls have closed — status must not read as upcoming.
    race = _ky_senate_race(status=RaceStatus.UPCOMING)
    after_close = datetime(2026, 11, 3, 23, 30, tzinfo=timezone.utc)
    assert calendar_service.effective_status(race, KY_POLL_CLOSES, after_close) == RaceStatus.LIVE


def test_effective_status_called_stays_called():
    race = _ky_senate_race(status=RaceStatus.CALLED)
    after_close = datetime(2026, 11, 4, 1, 0, tzinfo=timezone.utc)
    assert calendar_service.effective_status(race, KY_POLL_CLOSES, after_close) == RaceStatus.CALLED


def test_latest_poll_close_et_converts_correctly():
    et_close = calendar_service.latest_poll_close_et(ELECTION_DATE, KY_POLL_CLOSES)
    # Central 18:00 CT = 19:00 ET, which is later than Eastern's 18:00 ET.
    assert et_close.hour == 19
    assert et_close.tzinfo is not None
