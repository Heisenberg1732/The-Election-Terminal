"""Election calendar / poll-close time logic.

Per CLAUDE.md: poll-close times are always stored as local time + explicit
IANA tzinfo, converted to Eastern only at render/decision time — never
pre-converted and stored — so DST and split-timezone states (KY, FL, IN, MI,
ND, SD, TX, KS, NE, ...) are handled correctly.

"Has this race happened yet" is derived by comparing wall-clock time against
poll-close time(s), never by whether result rows exist — a feed outage must
not make a completed election look upcoming.
"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.models.election import PollClose, Race, RaceStatus

EASTERN = ZoneInfo("America/New_York")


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


def latest_poll_close_et(election_date: date, poll_closes: list[PollClose]) -> datetime | None:
    """Latest close time across all regions, converted to Eastern for display."""
    closes = poll_close_datetimes(election_date, poll_closes)
    if not closes:
        return None
    return max(closes).astimezone(EASTERN)


def effective_status(race: Race, poll_closes: list[PollClose], now: datetime) -> RaceStatus:
    """The race's true status right now.

    - Before any relevant polls close: always UPCOMING, regardless of stored status.
    - Once the results provider has explicitly marked the race CALLED, stay CALLED.
    - Otherwise, once polls have closed: LIVE (results pending/partial), even if
      no ResultSnapshot rows exist yet (e.g. a feed outage) — closed polls never
      revert to looking "upcoming".
    """
    if not any_polls_closed(race.election_date, poll_closes, now):
        return RaceStatus.UPCOMING

    if race.status == RaceStatus.CALLED:
        return RaceStatus.CALLED

    return RaceStatus.LIVE


def overall_status(races: list[Race], poll_closes: list[PollClose], now: datetime) -> tuple[str, datetime | None]:
    """Collapse a set of Race rows into one status + (if still upcoming) the
    earliest upcoming poll-close time — shared by the national per-state
    rollup, the per-district rollup (House district list), and the ticker's
    election-day/polls-closed items, since all of them boil down to the same
    "any LIVE -> LIVE; all CALLED -> CALLED; else UPCOMING" verdict over
    whatever races apply.
    """
    statused = [(r, effective_status(r, poll_closes, now).value) for r in races]
    statuses = [s for _, s in statused]

    if "LIVE" in statuses:
        overall = "LIVE"
    elif all(s == "CALLED" for s in statuses):
        overall = "CALLED"
    else:
        overall = "UPCOMING"

    next_close = None
    if overall == "UPCOMING":
        close_times = [
            latest_poll_close_et(r.election_date, poll_closes)
            for r, s in statused if s == "UPCOMING"
        ]
        close_times = [c for c in close_times if c is not None]
        if close_times:
            next_close = min(close_times)

    return overall, next_close
