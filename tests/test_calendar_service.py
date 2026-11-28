from datetime import date, datetime, time, timezone

from app.models.election import ElectionType, Office, OfficeType, PollClose, Race, RaceStatus
from app.services import calendar_service
from tests.fixtures.florida import FL_POLL_CLOSES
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


def _fl_senate_race(status=RaceStatus.UPCOMING) -> Race:
    office = Office(state_fips="12", type=OfficeType.SENATE, district=None)
    race = Race(
        office_id=None,
        election_type=ElectionType.GENERAL,
        party=None,
        election_date=ELECTION_DATE,
        status=status,
    )
    race.office = office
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


def test_effective_poll_close_et_uses_first_close_for_a_progressive_state():
    # Kentucky reports progressively (see the fixture's own citation) --
    # the effective/displayed close time is the FIRST (Eastern, 18:00 ET =
    # 23:00 UTC) region's close, not the last (Central, 19:00 ET).
    et_close = calendar_service.effective_poll_close_et(ELECTION_DATE, KY_POLL_CLOSES)
    assert et_close.hour == 18
    assert et_close.tzinfo is not None


def test_effective_poll_close_et_uses_last_close_for_a_withhold_until_all_state():
    et_close = calendar_service.effective_poll_close_et(ELECTION_DATE, FL_POLL_CLOSES)
    # Eastern FL closes 19:00 ET; Panhandle closes 19:00 CT = 20:00 ET.
    # FL withholds until fully closed, so the effective/displayed time is
    # the LATER one.
    assert et_close.hour == 20


def test_is_split_true_for_multi_region_state():
    assert calendar_service.is_split(ELECTION_DATE, KY_POLL_CLOSES) is True


def test_is_split_false_for_single_region_state():
    single = [KY_POLL_CLOSES[0]]
    assert calendar_service.is_split(ELECTION_DATE, single) is False


def test_region_closes_et_lists_every_region_sorted_earliest_first():
    regions = calendar_service.region_closes_et(ELECTION_DATE, KY_POLL_CLOSES)
    assert [r["label"] for r in regions] == ["Eastern KY", "Western KY"]
    assert regions[0]["close_et"].hour == 18
    assert regions[1]["close_et"].hour == 19


def test_split_disclosure_includes_regions_when_split():
    disclosure = calendar_service.split_disclosure(ELECTION_DATE, KY_POLL_CLOSES)
    assert disclosure["is_split"] is True
    assert len(disclosure["regions"]) == 2
    assert all(isinstance(r["close_et"], str) for r in disclosure["regions"])


def test_split_disclosure_no_regions_when_not_split():
    single = [KY_POLL_CLOSES[0]]
    disclosure = calendar_service.split_disclosure(ELECTION_DATE, single)
    assert disclosure == {"is_split": False, "regions": []}


def test_split_disclosure_handles_none_election_date():
    assert calendar_service.split_disclosure(None, KY_POLL_CLOSES) == {"is_split": False, "regions": []}


def test_effective_status_upcoming_state_waits_for_all_regions_closed():
    # Florida withholds all results until the whole state has closed (see
    # FL_POLL_CLOSES) -- unlike Kentucky, "any region closed" must NOT be
    # enough to go LIVE.
    race = _fl_senate_race(status=RaceStatus.UPCOMING)
    # Eastern FL: 19:00 EST (post-DST, UTC-5) = 00:00 UTC Nov 4. Panhandle:
    # 19:00 CST (UTC-6) = 01:00 UTC Nov 4 -- later in absolute terms despite
    # the same "7pm local", same off-by-one-timezone shape as Kentucky's fixture.
    only_eastern_closed = datetime(2026, 11, 4, 0, 30, tzinfo=timezone.utc)
    assert calendar_service.effective_status(race, FL_POLL_CLOSES, only_eastern_closed) == RaceStatus.UPCOMING

    both_closed = datetime(2026, 11, 4, 1, 30, tzinfo=timezone.utc)
    assert calendar_service.effective_status(race, FL_POLL_CLOSES, both_closed) == RaceStatus.LIVE


# ---------- overall_status: a superseded primary must not taint the verdict ----------
#
# Real regression this guards (2026-08-22): Alabama's real Senate Republican
# primary never crossed the real outright majority AL law requires, so it
# went to a real, already-CALLED runoff -- but the first round's own
# Race.status never gets touched once that happens (see race_calling_
# service.clinched_leader_from_snapshots's require_majority parameter), so
# it stays LIVE forever. That stale LIVE was bleeding into overall_status's
# "any LIVE -> LIVE" rule, showing the whole AL Senate race as if it were
# currently live -- instead of the real answer, UPCOMING (same as every
# other state whose primary is long since decided and only the general,
# months out, remains).

# Alabama is single-timezone (Central) -- no real split-timezone complexity
# needed for these tests, just a real close time for each of the three real
# election dates involved (first round, runoff, general) so effective_status
# has something real to compute "has this closed yet" from.
AL_POLL_CLOSES = [
    PollClose(state_fips="01", election_date=d, local_close_time=time(19, 0), timezone="America/Chicago")
    for d in (date(2026, 5, 19), date(2026, 6, 16), date(2026, 11, 3))
]


def _al_senate_race(
    race_id: int, election_type, party, election_date, status, is_runoff: bool = False,
) -> Race:
    office = Office(state_fips="01", type=OfficeType.SENATE, district=None)
    race = Race(
        id=race_id, office_id=1, election_type=election_type, party=party,
        election_date=election_date, status=status, is_runoff=is_runoff,
    )
    race.office = office
    return race


def test_overall_status_ignores_a_first_round_primary_a_real_runoff_already_decided():
    now = datetime(2026, 8, 22, tzinfo=timezone.utc)
    first_round = _al_senate_race(24, ElectionType.PRIMARY, "REP", date(2026, 5, 19), RaceStatus.LIVE)
    dem_primary = _al_senate_race(25, ElectionType.PRIMARY, "DEM", date(2026, 5, 19), RaceStatus.CALLED)
    rep_runoff = _al_senate_race(147, ElectionType.PRIMARY, "REP", date(2026, 6, 16), RaceStatus.CALLED, is_runoff=True)
    dem_runoff = _al_senate_race(148, ElectionType.PRIMARY, "DEM", date(2026, 6, 16), RaceStatus.CALLED, is_runoff=True)
    general = _al_senate_race(158, ElectionType.GENERAL, None, date(2026, 11, 3), RaceStatus.UPCOMING)

    overall, _next_close, _election_date = calendar_service.overall_status(
        [first_round, dem_primary, rep_runoff, dem_runoff, general], AL_POLL_CLOSES, now
    )

    assert overall == "UPCOMING"  # not "LIVE" -- the stale first round must not taint this


def test_overall_status_still_reports_live_for_a_genuinely_unresolved_first_round():
    # Same shape, but with no real runoff yet -- the first round's own LIVE
    # status is real and current here, so it must still count.
    now = datetime(2026, 8, 22, tzinfo=timezone.utc)
    first_round = _al_senate_race(24, ElectionType.PRIMARY, "REP", date(2026, 5, 19), RaceStatus.LIVE)
    general = _al_senate_race(158, ElectionType.GENERAL, None, date(2026, 11, 3), RaceStatus.UPCOMING)

    overall, _next_close, _election_date = calendar_service.overall_status(
        [first_round, general], AL_POLL_CLOSES, now
    )

    assert overall == "LIVE"


def test_overall_status_still_live_when_the_runoff_itself_hasnt_happened_yet():
    # South Carolina's real shape (2026-08-22): the first round is done
    # counting (real top-two already advanced) but its own real runoff is
    # still 3 days out -- unlike Alabama's already-CALLED runoff, this
    # first round's own LIVE status must NOT be excluded, since it's the
    # real, current signal that this Senate race is still genuinely
    # unresolved (an imminent runoff), not the AL case (fully decided,
    # nothing left but a distant November general).
    now = datetime(2026, 8, 22, tzinfo=timezone.utc)
    sc_poll_closes = [
        PollClose(state_fips="45", election_date=d, local_close_time=time(19, 0), timezone="America/New_York")
        for d in (date(2026, 8, 11), date(2026, 8, 25), date(2026, 11, 3))
    ]
    first_round = Race(
        id=1919, office_id=29, election_type=ElectionType.PRIMARY, party="REP",
        election_date=date(2026, 8, 11), status=RaceStatus.LIVE, is_runoff=False,
    )
    first_round.office = Office(state_fips="45", type=OfficeType.SENATE, district=None)
    runoff = Race(
        id=1923, office_id=29, election_type=ElectionType.PRIMARY, party="REP",
        election_date=date(2026, 8, 25), status=RaceStatus.UPCOMING, is_runoff=True,
    )
    runoff.office = first_round.office
    general = Race(
        id=171, office_id=29, election_type=ElectionType.GENERAL, party=None,
        election_date=date(2026, 11, 3), status=RaceStatus.UPCOMING, is_runoff=False,
    )
    general.office = first_round.office

    overall, _next_close, _election_date = calendar_service.overall_status(
        [first_round, runoff, general], sc_poll_closes, now
    )

    assert overall == "LIVE"


# ---------- overall_status_toward_seat ----------
#
# Real gap this closes (2026-09-01, Massachusetts's own real Sept 1 State
# Primary): the instant a state's primary polls close, ordinary
# overall_status reads LIVE/CALLED -- the same verdict this app's map uses
# for an actually-decided seat -- even though the real general election
# (the one that actually decides who holds office) is still two months
# out. overall_status_toward_seat exists specifically to keep a primary's
# own LIVE/CALLED status from misrepresenting the SEAT as settled.

MA_POLL_CLOSES = [
    PollClose(state_fips="25", election_date=date(2026, 9, 1), local_close_time=time(20, 0), timezone="America/New_York"),
    PollClose(state_fips="25", election_date=date(2026, 11, 3), local_close_time=time(20, 0), timezone="America/New_York"),
]


def _ma_race(office_id, election_type, party, election_date, status, is_runoff=False) -> Race:
    race = Race(
        office_id=office_id, election_type=election_type, party=party,
        election_date=election_date, status=status, is_runoff=is_runoff,
    )
    race.office = Office(state_fips="25", type=OfficeType.SENATE, district=None)
    return race


def test_overall_status_toward_seat_no_general_at_all_reads_upcoming():
    # MA Senate's real shape the instant polls closed tonight: only two
    # PRIMARY races exist (both parties), no GENERAL row at all yet.
    now = datetime(2026, 9, 2, 0, 30, tzinfo=timezone.utc)  # just after 8pm ET close
    dem_primary = _ma_race(501, ElectionType.PRIMARY, "DEM", date(2026, 9, 1), RaceStatus.LIVE)
    rep_primary = _ma_race(501, ElectionType.PRIMARY, "REP", date(2026, 9, 1), RaceStatus.LIVE)

    overall, next_close, _ed = calendar_service.overall_status_toward_seat(
        [dem_primary, rep_primary], MA_POLL_CLOSES, now
    )

    assert overall == "UPCOMING"
    assert next_close is None  # no real general race to report a close time for


def test_overall_status_toward_seat_one_party_uncontested_other_still_live():
    # MA-06's real shape (2026-09-01): the Republican primary was
    # uncontested and got CALLED the moment polls closed, and its nominee
    # was already promoted onto a real GENERAL race -- but the Democratic
    # primary is a genuine six-way contest still LIVE. The seat itself
    # must still read UPCOMING, not LIVE, despite the populated GENERAL.
    now = datetime(2026, 9, 2, 0, 30, tzinfo=timezone.utc)
    dem_primary = _ma_race(506, ElectionType.PRIMARY, "DEM", date(2026, 9, 1), RaceStatus.LIVE)
    rep_primary = _ma_race(506, ElectionType.PRIMARY, "REP", date(2026, 9, 1), RaceStatus.CALLED)
    general = _ma_race(506, ElectionType.GENERAL, None, date(2026, 11, 3), RaceStatus.UPCOMING)

    overall, _next_close, _ed = calendar_service.overall_status_toward_seat(
        [dem_primary, rep_primary, general], MA_POLL_CLOSES, now
    )

    assert overall == "UPCOMING"


def test_overall_status_toward_seat_both_primaries_called_behaves_normally():
    # Once EVERY primary for the office is actually decided, the seat's
    # own status is governed normally by whatever's left (here, just the
    # still-upcoming general) -- same real shape as Georgia's Senate race.
    now = datetime(2026, 9, 2, 0, 30, tzinfo=timezone.utc)
    dem_primary = _ma_race(507, ElectionType.PRIMARY, "DEM", date(2026, 9, 1), RaceStatus.CALLED)
    rep_primary = _ma_race(507, ElectionType.PRIMARY, "REP", date(2026, 9, 1), RaceStatus.CALLED)
    general = _ma_race(507, ElectionType.GENERAL, None, date(2026, 11, 3), RaceStatus.UPCOMING)

    overall, _next_close, _ed = calendar_service.overall_status_toward_seat(
        [dem_primary, rep_primary, general], MA_POLL_CLOSES, now
    )

    assert overall == "UPCOMING"


def test_overall_status_toward_seat_multi_office_aggregate_not_tainted_by_one_live_district():
    # The real national-map/per-state shape: one office (MA-02, uncontested,
    # already-CALLED) alongside another (MA-06, still genuinely contested)
    # under the same state-level rollup -- the whole aggregate must read
    # UPCOMING, not LIVE, exactly like the real MA House rollup did once
    # this function was wired into routes_map.py's _state_summaries.
    now = datetime(2026, 9, 2, 0, 30, tzinfo=timezone.utc)
    ma02_primary = _ma_race(502, ElectionType.PRIMARY, "DEM", date(2026, 9, 1), RaceStatus.CALLED)
    ma02_general = _ma_race(502, ElectionType.GENERAL, None, date(2026, 11, 3), RaceStatus.UPCOMING)
    ma06_dem_primary = _ma_race(506, ElectionType.PRIMARY, "DEM", date(2026, 9, 1), RaceStatus.LIVE)
    ma06_rep_primary = _ma_race(506, ElectionType.PRIMARY, "REP", date(2026, 9, 1), RaceStatus.CALLED)
    ma06_general = _ma_race(506, ElectionType.GENERAL, None, date(2026, 11, 3), RaceStatus.UPCOMING)

    overall, _next_close, _ed = calendar_service.overall_status_toward_seat(
        [ma02_primary, ma02_general, ma06_dem_primary, ma06_rep_primary, ma06_general], MA_POLL_CLOSES, now
    )

    assert overall == "UPCOMING"


def test_overall_status_toward_seat_leaves_a_real_runoff_untouched():
    # South Carolina's real shape, run through overall_status_toward_seat
    # instead of plain overall_status -- a real runoff still counts on its
    # own terms (LIVE) even while its office's first-round REP primary
    # technically preceded it without needing to be independently "CALLED"
    # by this function's own gate (the runoff bypasses the gate entirely).
    now = datetime(2026, 8, 22, tzinfo=timezone.utc)
    sc_poll_closes = [
        PollClose(state_fips="45", election_date=d, local_close_time=time(19, 0), timezone="America/New_York")
        for d in (date(2026, 8, 11), date(2026, 8, 25), date(2026, 11, 3))
    ]
    first_round = Race(
        id=1919, office_id=29, election_type=ElectionType.PRIMARY, party="REP",
        election_date=date(2026, 8, 11), status=RaceStatus.LIVE, is_runoff=False,
    )
    first_round.office = Office(state_fips="45", type=OfficeType.SENATE, district=None)
    runoff = Race(
        id=1923, office_id=29, election_type=ElectionType.PRIMARY, party="REP",
        election_date=date(2026, 8, 25), status=RaceStatus.UPCOMING, is_runoff=True,
    )
    runoff.office = first_round.office
    general = Race(
        id=171, office_id=29, election_type=ElectionType.GENERAL, party=None,
        election_date=date(2026, 11, 3), status=RaceStatus.UPCOMING, is_runoff=False,
    )
    general.office = first_round.office

    overall, _next_close, _ed = calendar_service.overall_status_toward_seat(
        [first_round, runoff, general], sc_poll_closes, now
    )

    assert overall == "LIVE"


def test_overall_status_toward_seat_empty_result_never_vacuously_called():
    # Every race under consideration belongs to an office whose primary
    # slate isn't fully settled -- seat_deciding ends up empty, and this
    # must return UPCOMING, never "CALLED" (which all([]) would otherwise
    # vacuously satisfy).
    now = datetime(2026, 9, 2, 0, 30, tzinfo=timezone.utc)
    dem_primary = _ma_race(508, ElectionType.PRIMARY, "DEM", date(2026, 9, 1), RaceStatus.LIVE)

    overall, next_close, election_date = calendar_service.overall_status_toward_seat(
        [dem_primary], MA_POLL_CLOSES, now
    )

    assert overall == "UPCOMING"
    assert next_close is None
    assert election_date is None
