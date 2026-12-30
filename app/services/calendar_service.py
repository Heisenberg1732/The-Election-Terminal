"""Election calendar / poll-close time logic.

Per CLAUDE.md: poll-close times are always stored as local time + explicit
IANA tzinfo, converted to Eastern only at render/decision time — never
pre-converted and stored — so DST and split-timezone states (KY, FL, IN, MI,
ND, SD, TX, KS, NE, ...) are handled correctly.

"Has this race happened yet" is derived by comparing wall-clock time against
poll-close time(s), never by whether result rows exist — a feed outage must
not make a completed election look upcoming.

A split-timezone state's "one" effective poll-close moment (used for the
LIVE-status trigger, results-fetch trigger, and the single time shown to
users) is NOT always "the last region closes" — that's only true for a
state that actually withholds results until the whole state has closed
(confirmed real practice for FL/MI/SD/ID/OR, and the historically standard
approach generally). A state confirmed to instead publish results as each
region's own polls close (Kentucky; Texas with moderate confidence) uses
the FIRST region's close instead, since that's genuinely when results can
start existing. See PollClose.reports_progressively (a real, per-state
sourced fact — never assumed) and effective_poll_close_dt/effective_status
below. Regardless of which rule applies, a split state's *individual*
region close times are never hidden from the user — see region_closes_et,
used to disclose "this state has split poll-closing times, closing at
these times" rather than presenting one time as if it were the whole
picture.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.models.election import ElectionType, PollClose, Race, RaceStatus
from app.services.local_places import LOCAL_PLACE_FIPS

EASTERN = ZoneInfo("America/New_York")

# Arizona (America/Phoenix) never observes DST, so it's its own real,
# distinct IANA zone from America/Denver -- given its own disambiguating
# label here (only) so it never silently merges into "Mountain Time" next
# to Denver-zone states in national_general_election_summary's per-zone
# breakdown, even though the two genuinely share the same real clock time
# on THIS specific November election date (after Denver's own fall-back).
_EXTRA_FRIENDLY_ZONE_NAMES = {"America/Phoenix": "Mountain Time (Arizona)"}


def poll_close_datetimes(election_date: date, poll_closes: list[PollClose]) -> list[datetime]:
    """Resolve each PollClose row (local time + its own tz) to an aware UTC datetime.

    A state with a single timezone has one row; split-timezone states have one
    row per region, each with its own local close time and tz.
    """
    resolved = []
    for pc in poll_closes:
        if pc.election_date != election_date:
            continue
        local_dt = datetime.combine(pc.election_date, pc.local_close_time, tzinfo=ZoneInfo(pc.timezone))
        resolved.append(local_dt)
    return resolved


def all_polls_closed(election_date: date, poll_closes: list[PollClose], now: datetime) -> bool:
    """True once every timezone region for this election date has closed."""
    closes = poll_close_datetimes(election_date, poll_closes)
    if not closes:
        # No PollClose data ingested yet: never claim polls have closed.
        return False
    return now >= max(closes)


def any_polls_closed(election_date: date, poll_closes: list[PollClose], now: datetime) -> bool:
    """True once at least one timezone region has closed (results may start trickling in)."""
    closes = poll_close_datetimes(election_date, poll_closes)
    if not closes:
        return False
    return now >= min(closes)


def is_split(election_date: date, poll_closes: list[PollClose]) -> bool:
    """True when this state has more than one PollClose row for this
    election_date — i.e. a genuine (or at least separately-labeled, see
    region_closes_et's NE/TN note) multi-timezone poll close, worth
    disclosing rather than presenting as a single flat time."""
    return len({pc.region_label for pc in poll_closes if pc.election_date == election_date}) > 1


def _reports_progressively(election_date: date, poll_closes: list[PollClose]) -> bool:
    """The real, sourced per-state fact (see PollClose.reports_progressively)
    for this election_date — every matching row should carry the same
    value (it's a per-state fact just duplicated per region-row), so any
    True among them is enough to treat the whole state as progressive."""
    return any(pc.reports_progressively for pc in poll_closes if pc.election_date == election_date)


def effective_poll_close_dt(election_date: date, poll_closes: list[PollClose]) -> datetime | None:
    """The single poll-close moment to treat as authoritative for deciding
    whether results may exist yet: the FIRST region's close for a state
    confirmed to report results progressively as each region closes (e.g.
    Kentucky), otherwise (the default, and the majority-confirmed real
    practice — see PollClose.reports_progressively) the LAST region's
    close, since that's genuinely when results first become available.
    For a non-split state (one region) this is just that one close time
    either way. Returns an aware UTC-comparable datetime, not yet
    converted to Eastern — see effective_poll_close_et for display.
    """
    closes = poll_close_datetimes(election_date, poll_closes)
    if not closes:
        return None
    return min(closes) if _reports_progressively(election_date, poll_closes) else max(closes)


def effective_poll_close_et(election_date: date, poll_closes: list[PollClose]) -> datetime | None:
    """effective_poll_close_dt, converted to Eastern for display."""
    dt = effective_poll_close_dt(election_date, poll_closes)
    return dt.astimezone(EASTERN) if dt is not None else None


def region_closes_et(election_date: date, poll_closes: list[PollClose]) -> list[dict]:
    """Every region's own close time for this election_date, converted to
    Eastern and sorted earliest-first — the actual disclosure data for a
    split state (see is_split): "label" (None for a single-region state,
    always populated when is_split is True) and "close_et" (aware
    datetime). NE/TN's two regions resolve to the SAME close_et despite
    different local clock times/labels (see the CSV's own notes on those
    two states) — both still listed, since a Panhandle Nebraskan's polls
    genuinely close "at 6pm" on their own clock even though it's the same
    real moment as the rest of the state's 7pm.
    """
    rows = [pc for pc in poll_closes if pc.election_date == election_date]
    resolved = [
        {"label": pc.region_label, "close_et": datetime.combine(pc.election_date, pc.local_close_time, tzinfo=ZoneInfo(pc.timezone)).astimezone(EASTERN)}
        for pc in rows
    ]
    resolved.sort(key=lambda r: r["close_et"])
    return resolved


def split_disclosure(election_date: date | None, poll_closes: list[PollClose]) -> dict:
    """JSON-ready disclosure payload for a given election_date: whether
    this state's polls close at a single time or split across regions,
    and (only when split) every region's own label + ET close time —
    bundles is_split/region_closes_et for the API/ticker/tooltip call
    sites that all need the same shape. A None election_date (e.g. no
    upcoming race at all right now) yields the "not split" shape with an
    empty region list, since there's nothing to disclose.
    """
    if election_date is None:
        return {"is_split": False, "regions": []}
    split = is_split(election_date, poll_closes)
    regions = region_closes_et(election_date, poll_closes) if split else []
    return {
        "is_split": split,
        "regions": [{"label": r["label"], "close_et": r["close_et"].isoformat()} for r in regions],
    }


def poll_closes_for_district(
    db, state_fips: str, district_fips: str, poll_closes: list[PollClose], use_2024_boundaries: bool = False, *, zones: set[str] | None = None
) -> list[PollClose]:
    """The subset of a state's PollClose rows actually relevant to one
    House district -- most districts in a split-timezone state sit
    entirely within a single one of the state's regions (see
    app.geo.timezone_boundary.district_timezone_zones), so their own real
    close time is that one region's, not "whichever region closes first/
    last across the WHOLE state" the unfiltered whole-state list would
    otherwise imply. A district the real timezone line actually runs
    through keeps every region it genuinely reaches into, so
    effective_status/split_disclosure still correctly report it split.

    Real, user-directed feature (2026-08-23): a House district's own
    poll-close disclosure should reflect its own real geography, not just
    inherit its state's -- a district entirely on one side of a split
    state's timezone line has one real close time, not a "split" one.
    Falls back to the unfiltered list when this district's own zone set
    can't be determined at all (e.g. no county timezone data seeded yet
    for this state) -- the previous, real whole-state behavior, never a
    guess.
    """
    from app.geo.timezone_boundary import district_timezone_zones

    if zones is None:
        zones = district_timezone_zones(db, state_fips, district_fips, use_2024_boundaries)
    if not zones:
        return poll_closes
    filtered = [pc for pc in poll_closes if pc.timezone in zones]
    return filtered or poll_closes


def effective_status(race: Race, poll_closes: list[PollClose], now: datetime) -> RaceStatus:
    """The race's true status right now.

    - Before the state's effective poll-close moment (see
      effective_poll_close_dt — the first region's close for a state that
      reports progressively, otherwise the last region's close): always
      UPCOMING, regardless of stored status.
    - Once the results provider has explicitly marked the race CALLED, stay CALLED.
    - Otherwise, once polls have closed: LIVE (results pending/partial), even if
      no ResultSnapshot rows exist yet (e.g. a feed outage) — closed polls never
      revert to looking "upcoming".
    """
    effective_close = effective_poll_close_dt(race.election_date, poll_closes)
    if effective_close is None or now < effective_close:
        return RaceStatus.UPCOMING

    if race.status == RaceStatus.CALLED:
        return RaceStatus.CALLED

    return RaceStatus.LIVE


def is_city_first_round(race: Race) -> bool:
    """A nonpartisan city's first round: stored as a primary with no party, but it is the city's election itself."""
    return (race.election_type == ElectionType.PRIMARY and not getattr(race, "party", None) and not race.is_runoff
            and getattr(getattr(race, "office", None), "state_fips", None) in LOCAL_PLACE_FIPS)


def without_empty_runoffs(races: list[Race]) -> list[Race]:
    """Drops a city's listed runoff while it has nobody in it: it is filled only when a first round sends two on, so after an outright win it is never held."""
    firsts = {(r.office_id, r.election_date.year) for r in races if is_city_first_round(r)}
    if not firsts:
        return races
    return [r for r in races
            if not (r.election_type == ElectionType.GENERAL and (r.office_id, r.election_date.year) in firsts and not any(not c.withdrawn for c in r.candidates))]


def _excluding_superseded_primaries(
    races: list[Race], poll_closes: list[PollClose], now: datetime
) -> list[Race]:
    """Drops a non-runoff PRIMARY race that a LATER one (or a real,
    ALREADY-DECIDED runoff) for the same office/party has already
    superseded -- the exact same real-world supersession general_
    candidate_derivation.py's own roster-building already respects (a
    runoff, or a later primary re-run after e.g. a real mid-decade
    redistricting map change, decides who the real nominee is, not the
    earlier round it replaced).

    Real, confirmed regression this guards (2026-08-22): Alabama's real
    Senate Republican primary never crossed the real outright majority AL
    law requires, so it went to a real, already-CALLED runoff -- but the
    first round's OWN Race.status never gets touched once that happens
    (its job was only to decide who advances, see clinched_leader_from_
    snapshots's require_majority parameter), so it stays LIVE forever.
    Left alone, that stale LIVE bled into overall_status's "any LIVE ->
    LIVE" rule, showing all of Alabama's Senate race -- runoff and all
    already decided, general still months out -- as if it were currently
    live, instead of the real answer (UPCOMING, same as every other state
    whose primary is long since decided and only the general remains).

    Deliberately gated on the runoff itself being effective_status ==
    CALLED, not just existing as a real Race row -- unlike Alabama, South
    Carolina's real Aug 25, 2026 Senate special runoff hadn't happened yet
    at the time this was written, and the first round's own real, still-
    unresolved LIVE status (its own top-two genuinely not settled until
    that runoff actually happens) is exactly the real, current signal a
    user checking the map needs to see -- excluding it early would have
    wrongly shown South Carolina as quiet gray "UPCOMING" while a real,
    imminent runoff was 3 days out. A first round with NO runoff at all
    yet (just multiple non-runoff primaries for the same party, e.g.
    Alabama's real 2026 mid-decade-redistricting special-primary do-overs)
    has no such live-signal concern -- the latest one by date is always
    the real, currently-authoritative round regardless of its own status,
    same as general_candidate_derivation.py's own unconditional rule.
    """
    by_office_party: dict[tuple[int, str], list[Race]] = {}
    others = []
    for r in races:
        if r.election_type == ElectionType.PRIMARY and not r.is_runoff and r.party is not None:
            by_office_party.setdefault((r.office_id, r.party), []).append(r)
        else:
            others.append(r)
    kept = list(others)
    for (office_id, party), group in by_office_party.items():
        runoff = next(
            (r for r in races if r.office_id == office_id and r.party == party and r.is_runoff), None
        )
        if runoff is not None:
            if effective_status(runoff, poll_closes, now) == RaceStatus.CALLED:
                continue  # every non-runoff primary in this group is superseded by the now-decided runoff (already in `others`)
            kept.extend(group)  # runoff isn't decided yet -- the first round's own real status still matters
            continue
        kept.append(max(group, key=lambda r: r.election_date))
    return kept


def overall_status(
    races: list[Race], poll_closes: list[PollClose], now: datetime
) -> tuple[str, datetime | None, date | None]:
    """Collapse a set of Race rows into one status + (if still upcoming) the
    earliest upcoming poll-close time and the election_date it came from —
    shared by the national per-state rollup, the per-district rollup (House
    district list), and the ticker's election-day/polls-closed items, since
    all of them boil down to the same "any LIVE -> LIVE; all CALLED ->
    CALLED; else UPCOMING" verdict over whatever races apply. The returned
    election_date lets a caller then ask is_split/region_closes_et about
    the SPECIFIC election this next_close time actually belongs to, rather
    than guessing when a state has races on more than one election_date.

    A superseded non-runoff primary (see _excluding_superseded_primaries)
    never enters this verdict -- its own stale status would otherwise
    wrongly taint the aggregate for a real, already-decided runoff or
    later primary that's moved on without it.
    """
    statused = [
        (r, effective_status(r, poll_closes, now).value)
        for r in _excluding_superseded_primaries(races, poll_closes, now)
    ]
    statuses = [s for _, s in statused]

    if "LIVE" in statuses:
        overall = "LIVE"
    elif all(s == "CALLED" for s in statuses):
        overall = "CALLED"
    else:
        overall = "UPCOMING"

    next_close = None
    next_close_election_date = None
    if overall == "UPCOMING":
        dated_closes = [
            (effective_poll_close_et(r.election_date, poll_closes), r.election_date)
            for r, s in statused if s == "UPCOMING"
        ]
        dated_closes = [(c, d) for c, d in dated_closes if c is not None]
        if dated_closes:
            next_close, next_close_election_date = min(dated_closes, key=lambda cd: cd[0])

    return overall, next_close, next_close_election_date


def overall_status_toward_seat(
    races: list[Race], poll_closes: list[PollClose], now: datetime
) -> tuple[str, datetime | None, date | None]:
    """Same collapse as overall_status, except a first-round, non-runoff
    PRIMARY race never gets to report LIVE or CALLED on its own for an
    office that has no real GENERAL race yet -- its polls closing, or even
    the primary itself being called, settles that one contest but never
    the SEAT (the general election that actually decides who holds the
    office hasn't happened, and for a genuinely contested primary may not
    even exist as a Race row yet -- see
    app/services/general_candidate_derivation.py for when one gets
    created). Used by the map's per-state/per-district rollups, where
    green/PAST is meant to read as "this seat is decided or being decided
    live", never "a primary happened somewhere under it."

    Real, confirmed gap this closes (2026-09-01, Massachusetts's own real
    Sept 1 State Primary): every one of MA's contested Senate/House
    primaries went LIVE the instant their polls closed, and since no
    GENERAL race existed yet for those offices, the whole state read the
    identical green this app uses for an actually-decided seat -- highly
    misleading, since MA's real general election is still two months out.

    Deliberately NOT used by ticker_service.py's own "polls closed today"
    reporting -- that's correctly describing TODAY's specific contest,
    never a claim that the seat itself is settled, so a primary going LIVE
    the moment its polls close is exactly the real event it should report.

    An office with a real runoff mechanism (e.g. South Carolina's real Aug
    25, 2026 Senate special) is deferred entirely to ordinary
    overall_status rules instead of this function's own gate -- a still-
    uncalled first round there is genuine, current, informative LIVE
    status in its own right (an imminent runoff, not a distant general),
    exactly the real shape test_overall_status_still_live_when_the_runoff_
    itself_hasnt_happened_yet/test_overall_status_ignores_a_first_round_
    primary_a_real_runoff_already_decided already lock in. This function's
    own gate below exists for the genuinely different real shape of a
    state with no primary-runoff mechanism at all (Massachusetts has
    none), where "not yet called" means the general hasn't even been
    scheduled as far as this office is concerned.

    Gated per OFFICE, not merely on whether a GENERAL race row exists --
    confirmed live: every one of MA's own House districts already has a
    GENERAL Race row seeded ahead of time, and general_candidate_
    derivation.py promotes each party's nominee onto it independently the
    moment THAT party's own primary is settled -- so a district split
    between one party's real, contested, still-undecided primary and the
    OTHER party's already-uncontested one (MA-06: a wide-open six-way
    Democratic primary, Republican nominee Micah Jones already promoted)
    ends up with a real, non-empty GENERAL race despite the seat itself
    being nowhere near decided. The real test that survives this case:
    every one of THIS office's own non-runoff PRIMARY races must be
    CALLED before any of that office's races get to count toward the
    seat -- an office with no primaries at all (a ballot measure, or an
    already-uncontested seat whose primary rows were never created)
    trivially passes.
    """
    races_by_office: dict[int, list[Race]] = {}
    for r in races:
        races_by_office.setdefault(r.office_id, []).append(r)

    seat_deciding: list[Race] = []
    for office_races in races_by_office.values():
        if any(is_city_first_round(r) for r in office_races):          # a city's first round counts live and can decide the seat by itself
            seat_deciding.extend(without_empty_runoffs(office_races))
            continue
        runoffs = [r for r in office_races if r.election_type == ElectionType.PRIMARY and r.is_runoff]
        if runoffs:
            seat_deciding.extend(office_races)
            continue
        primaries = [r for r in office_races if r.election_type == ElectionType.PRIMARY]
        all_primaries_called = all(
            effective_status(p, poll_closes, now) == RaceStatus.CALLED for p in primaries
        )
        if all_primaries_called:
            seat_deciding.extend(office_races)
        # else: this office's own primary slate isn't fully settled and
        # has no runoff mechanism -- nothing from it (not even a sibling
        # party's already-CALLED primary, or a GENERAL race a decided
        # party's nominee already got promoted onto) counts toward the
        # seat yet.

    if not seat_deciding:
        # Every race under consideration belongs to an office whose own
        # primary slate isn't fully settled -- genuinely still pending
        # toward the seat, and overall_status([], ...) would otherwise
        # misreport this as "CALLED" (an empty list vacuously satisfies
        # all()). The status itself is forced to UPCOMING for that reason,
        # but the real next poll-close time is still real, known, and
        # worth surfacing -- the state's own still-pending PRIMARY(-ies)
        # have a real scheduled close time of their own, so this still
        # asks overall_status for the earliest real upcoming close among
        # `races` (never just the empty seat_deciding list, which would
        # trivially find nothing).
        #
        # Real, confirmed gap this closes (2026-09-08, New Hampshire's own
        # real Sept 8, 2026 State Primary): overall_status_toward_seat
        # correctly reported "UPCOMING" for NH's Senate seat (its primary
        # not yet called), but always discarded the real next_close time
        # alongside it -- so the frontend's own poll-close countdown
        # (map_app.js's nationalTooltipHtml, gated on next_poll_close_et
        # being present) never had anything to show, even on the exact
        # day NH's own primary polls were closing.
        _, next_close, next_close_election_date = overall_status(races, poll_closes, now)
        return "UPCOMING", next_close, next_close_election_date
    return overall_status(seat_deciding, poll_closes, now)


def national_general_election_summary(db) -> dict:
    """Real, derived (never hardcoded per CLAUDE.md) summary of the current
    federal general election cycle for the world map's United States
    tooltip: the real Election Day, and -- for every real US timezone with
    at least one state's polls closing in it that day -- the real spread of
    local close times.

    The election_date is never assumed to be "the Tuesday after the first
    Monday in November" or any other computed rule -- it's read straight
    off this app's own real Race data (the single election_date shared by
    every real Senate/House/Governor GENERAL race; federal law fixes one
    uniform date nationally, confirmed by taking the most common real value
    on file rather than asserting it). Empty/None fields whenever no real
    GENERAL race data has been seeded yet, never a guessed placeholder.

    Each zone also gets a real, tz-aware instant (earliest_close_et/
    latest_close_et -- named "_et" only by this file's own existing
    convention, see close_et/region_closes_et above; the real ISO offset
    each one carries is what lets a caller convert it to ANY viewer's own
    clock, not just Eastern) alongside the zone's own plain local wall-clock
    strings (earliest_close/latest_close), so the world-map US tooltip can
    show every zone's close time converted to the person actually looking
    at it (see worldUsTooltipHtml in map_app.js) -- shown as a real min-max
    range rather than one collapsed number wherever states sharing a zone
    close at genuinely different local times (e.g. New York's 9pm ET vs.
    Georgia's 7pm ET, both "Eastern").
    """
    from app.models.election import Office, OfficeType  # local import: avoid a module-load-time cycle

    general_dates = [
        r.election_date
        for r in db.query(Race)
        .join(Office)
        .filter(
            Race.election_type == ElectionType.GENERAL,
            # Real Senate/House/Governor contests only -- excludes Margin
            # Maps' own HYPOTHETICAL_MARGIN office type, whose Race rows
            # carry a placeholder election_date (see margin_scenario_
            # service.py), not a real scheduled election.
            Office.type.in_([OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR]),
        )
        .all()
    ]
    if not general_dates:
        return {"election_date": None, "timezones": []}
    election_date = Counter(general_dates).most_common(1)[0][0]

    rows = db.query(PollClose).filter(PollClose.election_date == election_date).all()
    by_zone: dict[str, list] = {}
    for pc in rows:
        by_zone.setdefault(pc.timezone, []).append(pc.local_close_time)

    from app.geo.timezone_boundary import friendly_zone_name  # local import: avoid a module-load-time cycle

    zones = []
    for zone, times in by_zone.items():
        label = _EXTRA_FRIENDLY_ZONE_NAMES.get(zone) or friendly_zone_name(zone)
        earliest, latest = min(times), max(times)
        earliest_dt = datetime.combine(election_date, earliest, tzinfo=ZoneInfo(zone)).astimezone(EASTERN)
        latest_dt = datetime.combine(election_date, latest, tzinfo=ZoneInfo(zone)).astimezone(EASTERN)
        zones.append({
            "zone": zone,
            "label": label,
            "earliest_close": earliest.isoformat(timespec="minutes"),
            "latest_close": latest.isoformat(timespec="minutes"),
            "earliest_close_et": earliest_dt.isoformat(),
            "latest_close_et": latest_dt.isoformat(),
            "_sort_key": earliest_dt,
        })
    zones.sort(key=lambda z: z["_sort_key"])
    for z in zones:
        del z["_sort_key"]

    return {"election_date": election_date.isoformat(), "timezones": zones}
