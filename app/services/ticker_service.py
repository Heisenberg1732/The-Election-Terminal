"""Assembles the site-wide ticker's item list, in priority order:

1. Called key-race results (highest priority — these are what trigger the
   WebSocket "interrupt" in live_updater.py)
2. Live (uncalled) key-race results
3. "Polls have closed in X" announcements
4. "Election today, polls close at Y ET" announcements
5. Called non-key-race results
6. Live non-key-race results
7. Latest polling in key races (Senate/House/Governor)
8. Latest election-news headlines (see ingestion/headlines.csv)

"Has an election happened/is it live" is always derived from poll-close
time vs. now (see calendar_service), never from stored Race.status alone,
matching the rest of this app (CLAUDE.md: a feed outage must not make a
completed election look upcoming, and "final" must come from the results
themselves — see _round_summary's identical is_final derivation in
app/api/routes_map.py — not a separately-stored status flag).

Results/election-day items only appear during a race's "live window" — from
midnight ET on its election_date through 6:00 AM ET the next morning (see
_in_live_window) — matching the requested "cycles all night, then reverts
to normal polls/headlines cycling" behavior.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, joinedload

from app.models.election import (
    Candidate,
    ElectionType,
    Headline,
    Office,
    OfficeType,
    PollClose,
    Race,
    ResultSnapshot,
)
from app.services import calendar_service, polling_service

HEADLINE_LOOKBACK_DAYS = 30
HEADLINE_LIMIT = 8
KEY_RACE_OFFICE_TYPES = (OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR)


def _in_live_window(election_date: date, now_et: datetime) -> bool:
    """True from midnight ET on election_date through 6:00 AM ET the next
    day — the window during which results keep cycling in the ticker."""
    start = datetime.combine(election_date, datetime.min.time(), tzinfo=calendar_service.EASTERN)
    end = datetime.combine(election_date + timedelta(days=1), datetime.min.time().replace(hour=6), tzinfo=calendar_service.EASTERN)
    return start <= now_et < end


def _party_short(party: str | None) -> str:
    fam = polling_service.party_family(party)
    return {"DEM": "D", "REP": "R"}.get(fam, party or "")


def _office_label(office: Office) -> str:
    if office.type == OfficeType.SENATE:
        return "Senate"
    if office.type == OfficeType.GOVERNOR:
        return "Governor"
    if office.type == OfficeType.LIEUTENANT_GOVERNOR:
        return "Lieutenant Governor"
    if office.type == OfficeType.ATTORNEY_GENERAL:
        return "Attorney General"
    if office.type == OfficeType.SECRETARY_OF_STATE:
        return "Secretary of State"
    if office.type == OfficeType.HOUSE:
        return f"House District {office.district}" if office.district else "House"
    return "Statewide"


def _format_et_time(dt: datetime) -> str:
    hour = dt.hour % 12 or 12
    period = "AM" if dt.hour < 12 else "PM"
    return f"{hour}:{dt.minute:02d} {period}"


def _order_items(
    results: list[dict],
    polls_closed: list[dict],
    election_today: list[dict],
    key_polls: list[dict],
    headlines: list[dict],
) -> list[dict]:
    """Pure priority ordering over already-fetched plain item dicts."""
    called_key = [i for i in results if i["kind"] == "result_called" and i["is_key"]]
    live_key = [i for i in results if i["kind"] == "result_live" and i["is_key"]]
    called_other = [i for i in results if i["kind"] == "result_called" and not i["is_key"]]
    live_other = [i for i in results if i["kind"] == "result_live" and not i["is_key"]]
    return called_key + live_key + polls_closed + election_today + called_other + live_other + key_polls + headlines


def _result_items(db: Session, now_et: datetime) -> list[dict]:
    """Latest statewide result per race whose election_date is in today's
    "live window" (today or, overnight, yesterday) — same latest-per-
    candidate reduction _round_summary uses in app/api/routes_map.py.
    """
    today = now_et.date()
    races = (
        db.query(Race)
        .join(Office)
        .options(joinedload(Race.office).joinedload(Office.state))
        .filter(Race.election_date.in_([today, today - timedelta(days=1)]))
        .all()
    )

    items: list[dict] = []
    for race in races:
        if not _in_live_window(race.election_date, now_et):
            continue

        snapshots = (
            db.query(ResultSnapshot)
            .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None))
            .all()
        )
        if not snapshots:
            continue

        latest_by_candidate: dict[int, ResultSnapshot] = {}
        for s in snapshots:
            cur = latest_by_candidate.get(s.candidate_id)
            if cur is None or s.timestamp > cur.timestamp:
                latest_by_candidate[s.candidate_id] = s
        latest = list(latest_by_candidate.values())
        if not latest:
            continue

        candidates_by_id = {
            c.id: c for c in db.query(Candidate).filter(Candidate.id.in_(latest_by_candidate.keys())).all()
        }
        ranked = sorted(latest, key=lambda s: s.vote_pct if s.vote_pct is not None else -1, reverse=True)
        leader = ranked[0]
        leader_cand = candidates_by_id.get(leader.candidate_id)
        if leader_cand is None:
            continue

        state = race.office.state
        office_label = _office_label(race.office)
        is_final = all(s.is_final for s in latest)

        if is_final:
            text = f"★ CALLED: {state.name} {office_label} — {leader_cand.name} ({_party_short(leader_cand.party)}) wins"
            kind = "result_called"
        else:
            pct = f"{leader.vote_pct * 100:.1f}%" if leader.vote_pct is not None else "—"
            reporting = f"{leader.pct_reporting * 100:.0f}%" if leader.pct_reporting is not None else "—"
            text = f"{state.name} {office_label}: {leader_cand.name} ({_party_short(leader_cand.party)}) leads {pct} — {reporting} reporting"
            kind = "result_live"

        items.append({
            "id": f"result-{race.id}",
            "kind": kind,
            "is_key": race.office.is_key_race,
            "interrupt": kind == "result_called" and race.office.is_key_race,
            "text": text,
        })
    return items


def _election_day_and_polls_closed_items(db: Session, now_et: datetime) -> tuple[list[dict], list[dict]]:
    """Per state with an election today: "polls close at Y ET" while still
    UPCOMING, or "polls have closed" once LIVE — reusing
    calendar_service.overall_status for the same LIVE/CALLED/UPCOMING
    collapse the national map uses. A state whose races are all CALLED
    already gets no announcement — its result items speak for themselves.
    """
    today = now_et.date()
    races = (
        db.query(Race)
        .join(Office)
        .options(joinedload(Race.office).joinedload(Office.state))
        .filter(Race.election_date == today)
        .all()
    )
    if not races:
        return [], []

    state_fips_list = {r.office.state_fips for r in races}
    poll_closes = (
        db.query(PollClose)
        .filter(PollClose.state_fips.in_(state_fips_list), PollClose.election_date == today)
        .all()
    )
    poll_closes_by_state: dict[str, list[PollClose]] = {}
    for pc in poll_closes:
        poll_closes_by_state.setdefault(pc.state_fips, []).append(pc)

    races_by_state: dict[str, list[Race]] = {}
    for r in races:
        races_by_state.setdefault(r.office.state_fips, []).append(r)

    election_today_items: list[dict] = []
    polls_closed_items: list[dict] = []
    for state_fips, state_races in races_by_state.items():
        state = state_races[0].office.state
        pcs = poll_closes_by_state.get(state_fips, [])
        status, next_close = calendar_service.overall_status(state_races, pcs, now_et)
        is_key = any(r.office.is_key_race for r in state_races)

        if status == "UPCOMING":
            when = _format_et_time(next_close) if next_close else "an unannounced time"
            election_today_items.append({
                "id": f"election-today-{state_fips}",
                "kind": "election_today",
                "is_key": is_key,
                "interrupt": False,
                "text": f"ELECTION TODAY: Polls in {state.name} close at {when} ET",
            })
        elif status == "LIVE":
            polls_closed_items.append({
                "id": f"polls-closed-{state_fips}",
                "kind": "polls_closed",
                "is_key": is_key,
                "interrupt": False,
                "text": f"POLLS CLOSED: Polls have closed in {state.name}",
            })
    return election_today_items, polls_closed_items


def _key_race_poll_items(db: Session) -> list[dict]:
    """Latest aggregate polling (top two candidates) for every key
    Senate/House/Governor race, reusing polling_service.average_polling —
    the same house-effect-corrected averaging the per-race polling panel
    uses (app/api/routes_map.py's race_polling)."""
    offices = (
        db.query(Office)
        .options(joinedload(Office.state))
        .filter(Office.is_key_race.is_(True), Office.type.in_(KEY_RACE_OFFICE_TYPES))
        .all()
    )
    if not offices:
        return []

    office_ids = [o.id for o in offices]
    races = db.query(Race).filter(Race.office_id.in_(office_ids)).all()
    races_by_office: dict[int, list[Race]] = {}
    for r in races:
        races_by_office.setdefault(r.office_id, []).append(r)

    items: list[dict] = []
    for office in offices:
        office_races = races_by_office.get(office.id, [])
        if not office_races:
            continue
        # Prefer the GENERAL race; fall back to the most recently-dated race
        # on file (e.g. a primary, if no GENERAL row exists yet).
        race = next((r for r in office_races if r.election_type == ElectionType.GENERAL), None)
        if race is None:
            race = max(office_races, key=lambda r: r.election_date)

        result = polling_service.average_polling(db, race)
        if not result or len(result["averaged"]) < 2:
            continue
        leader, second = result["averaged"][0], result["averaged"][1]

        items.append({
            "id": f"poll-{office.id}",
            "kind": "poll",
            "is_key": True,
            "interrupt": False,
            "text": (
                f"{office.state.name} {_office_label(office)} — "
                f"{leader['name']} ({_party_short(leader['party'])}) {leader['avg_pct'] * 100:.0f}% vs. "
                f"{second['name']} ({_party_short(second['party'])}) {second['avg_pct'] * 100:.0f}%"
            ),
        })
    return items


def _headline_items(db: Session, now_et: datetime) -> list[dict]:
    cutoff = now_et.date() - timedelta(days=HEADLINE_LOOKBACK_DAYS)
    headlines = (
        db.query(Headline)
        .filter(Headline.published_at >= cutoff)
        .order_by(Headline.published_at.desc())
        .limit(HEADLINE_LIMIT)
        .all()
    )
    return [
        {
            "id": f"headline-{h.id}",
            "kind": "headline",
            "is_key": False,
            "interrupt": False,
            "text": h.headline,
        }
        for h in headlines
    ]


def build_ticker_items(db: Session, now_utc: datetime) -> list[dict[str, Any]]:
    now_et = now_utc.astimezone(calendar_service.EASTERN)
    results = _result_items(db, now_et)
    election_today, polls_closed = _election_day_and_polls_closed_items(db, now_et)
    key_polls = _key_race_poll_items(db)
    headlines = _headline_items(db, now_et)
    return _order_items(results, polls_closed, election_today, key_polls, headlines)
