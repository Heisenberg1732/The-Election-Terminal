"""Assembles the site-wide ticker's item list, in priority order:

1. Called key-race results (highest priority — these are what trigger the
   WebSocket "interrupt" in live_updater.py)
2. Live (uncalled) key-race results
3. "Polls have closed in X" announcements
4. "Election today, polls close at Y ET" announcements
5. Called non-key-race results
6. Live non-key-race results
7. Latest election-news headlines (see ingestion/headlines.csv); polling stories are left out
   of the US ticker -- it carries results, not polls

"Has an election happened/is it live" is always derived from poll-close
time vs. now (see calendar_service), never from stored Race.status alone,
matching the rest of this app (CLAUDE.md: a feed outage must not make a
completed election look upcoming, and "final" must come from the results
themselves — see _round_summary's identical is_final derivation in
app/api/routes_map.py — not a separately-stored status flag).

Results/election-day items for ordinary races only appear during a race's "live window" — from
midnight ET on its election_date through 6:00 AM ET the next morning (see
_in_live_window). A major battleground (key) race keeps its result on the ticker
for KEY_RACE_RESULT_DAYS after election day, so the closest, most-watched
contests stay on the ticker while they are being counted and after they are called.

build_ticker_items above is the US-scoped ticker (shown once a real country
is on screen — see app/static/js/map_app.js's setWorldNavVisible/
window.tickerScope). build_world_ticker_items is the World Map's own ticker
— real, cited international election headlines only (see Headline.country),
not the results/polls-closed categories above, since this app
has no real vote data for any country but the US.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session, joinedload

from app.models.election import (
    STATE_LEGISLATIVE_OFFICE_TYPES,
    Candidate,
    ElectionType,
    Headline,
    Office,
    OfficeType,
    PollClose,
    Race,
    RaceStatus,
    ResultSnapshot,
)
from app.services import early_first_estimate
from app.services.local_places import MAYOR_FIPS
from app.services import calendar_service, polling_service, race_calling_service, story_grouping
from app.services.snapshot_selection import authoritative_snapshots

HEADLINE_LOOKBACK_DAYS = 7
HEADLINE_LIMIT = 8
WORLD_HEADLINE_LIMIT = 36
WORLD_HEADLINE_LOOKBACK_DAYS = 7
WORLD_US_HEADLINE_CAP = 3
KEY_RACE_OFFICE_TYPES = (OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR)
KEY_RACE_RESULT_DAYS = 14                # how long after election day a battleground race's result stays on the ticker
# Opinion polls, not "head to the polls" or polling places and closing times, which are about voting.
_POLL_STORY = re.compile(r"(?<!to the )\bpoll(?:s|ing|ster|sters)?\b(?! (?:places?|stations?|sites?|workers?|open|clos))", re.IGNORECASE)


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
        return "Mayor" if office.state_fips in MAYOR_FIPS else "Governor"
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
    headlines: list[dict],
) -> list[dict]:
    """Pure priority ordering over already-fetched plain item dicts."""
    called_key = [i for i in results if i["kind"] == "result_called" and i["is_key"]]
    live_key = [i for i in results if i["kind"] == "result_live" and i["is_key"]]
    called_other = [i for i in results if i["kind"] == "result_called" and not i["is_key"]]
    live_other = [i for i in results if i["kind"] == "result_live" and not i["is_key"]]
    return called_key + live_key + polls_closed + election_today + called_other + live_other + headlines


def _result_items(db: Session, now_et: datetime) -> list[dict]:
    """Latest statewide result per race whose election_date is in today's
    "live window" (today or, overnight, yesterday) — same latest-per-
    candidate reduction _round_summary uses in app/api/routes_map.py.
    """
    today = now_et.date()
    not_legislative = ~Race.office.has(Office.type.in_(STATE_LEGISLATIVE_OFFICE_TYPES))
    races = (
        db.query(Race)
        .join(Office)
        .options(joinedload(Race.office).joinedload(Office.state))
        .filter(not_legislative, or_(
            Race.election_date.in_([today, today - timedelta(days=1)]),
            # a battleground race stays on the ticker after the live window: its general election, up to KEY_RACE_RESULT_DAYS back
            and_(Office.is_key_race.is_(True), Race.election_type == ElectionType.GENERAL, Race.election_date <= today,
                 Race.election_date >= today - timedelta(days=KEY_RACE_RESULT_DAYS)),
        ))
        .all()
    )

    items: list[dict] = []
    for race in races:
        in_window = _in_live_window(race.election_date, now_et)
        if not in_window and not race.office.is_key_race:
            continue

        # The indexed pick of the current statewide snapshot per candidate: the ticker is polled by every open page, and loading each race's whole snapshot history here (~17,500 rows
        # a poll, ~2 s of CPU) was a measured source of input lag. Same winners as best_snapshot_per_candidate over the full history (see snapshot_selection).
        snapshots = authoritative_snapshots(db, ResultSnapshot, race.id, statewide=True)
        if not snapshots:
            continue

        # Most authoritative snapshot per candidate, not simply latest by
        # timestamp -- see race_calling_service.best_snapshot_per_
        # candidate's own docstring.
        latest = list(race_calling_service.best_snapshot_per_candidate(snapshots).values())
        if not latest:
            continue

        candidates_by_id = {
            c.id: c for c in db.query(Candidate).filter(Candidate.id.in_([s.candidate_id for s in latest])).all()
        }
        ranked = sorted(latest, key=lambda s: s.vote_pct if s.vote_pct is not None else -1, reverse=True)
        leader = ranked[0]
        leader_cand = candidates_by_id.get(leader.candidate_id)
        if leader_cand is None:
            continue

        state = race.office.state
        office_label = _office_label(race.office)
        is_final = all(s.is_final for s in latest)
        called = is_final or race.status == RaceStatus.CALLED

        if called:
            flagged = next((s for s in latest if s.winner and candidates_by_id.get(s.candidate_id) is not None), None)
            winner_snap = flagged or leader
            winner_cand = candidates_by_id[winner_snap.candidate_id]
            share = f" ({winner_snap.vote_pct * 100:.2f}%)" if winner_snap.vote_pct is not None else ""
            text = f"★ CALLED: {state.name} {office_label} — {winner_cand.name} ({_party_short(winner_cand.party)}) wins{share}"
            kind = "result_called"
        else:
            pct = f"{leader.vote_pct * 100:.2f}%" if leader.vote_pct is not None else "—"
            reporting = f"{leader.pct_reporting * 100:.2f}% reporting" if leader.pct_reporting is not None else "— reporting"
            # Where early votes post before precincts, the share of precincts says nothing about the share of the vote: show what the results panel shows.
            estimate = early_first_estimate.vote_estimate(early_first_estimate.remaining_by_parish(db, race), sum(s.votes or 0 for s in latest), leader.pct_reporting, False)
            if estimate:
                reporting = f"{estimate[1] * 100:.0f}% expected vote in"
            text = f"{state.name} {office_label}: {leader_cand.name} ({_party_short(leader_cand.party)}) leads {pct} — {reporting}"
            kind = "result_live"

        items.append({
            "id": f"result-{race.id}",
            "kind": kind,
            "is_key": race.office.is_key_race,
            "interrupt": kind == "result_called" and race.office.is_key_race and in_window,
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
        .filter(Race.election_date == today, ~Race.office.has(Office.type.in_(STATE_LEGISLATIVE_OFFICE_TYPES)))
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
        status, next_close, next_close_election_date = calendar_service.overall_status(state_races, pcs, now_et)
        is_key = any(r.office.is_key_race for r in state_races)

        if status == "UPCOMING":
            when = _format_et_time(next_close) if next_close else "an unannounced time"
            is_split = next_close_election_date is not None and calendar_service.is_split(next_close_election_date, pcs)
            if is_split:
                # Disclose every region's own close time rather than the
                # single effective moment alone -- see calendar_service's
                # module docstring on why "one time" can misrepresent a
                # split state either way (too early for a state that
                # withholds until fully closed, or hiding that an earlier
                # region already has real results for one that reports
                # progressively).
                region_text = ", ".join(
                    f"{r['label'] or 'part of the state'} closes at {_format_et_time(r['close_et'])} ET"
                    for r in calendar_service.region_closes_et(next_close_election_date, pcs)
                )
                election_today_items.append({
                    "id": f"election-today-{state_fips}",
                    "kind": "election_today",
                    "is_key": is_key,
                    "interrupt": False,
                    "text": f"ELECTION TODAY: {state.name} has split poll-closing times — {region_text}",
                })
            else:
                election_today_items.append({
                    "id": f"election-today-{state_fips}",
                    "kind": "election_today",
                    "is_key": is_key,
                    "interrupt": False,
                    "text": f"ELECTION TODAY: Polls in {state.name} close at {when} ET",
                })
        elif status == "LIVE":
            # A progressive-reporting split state (see calendar_service's
            # module docstring; confirmed real for Kentucky) can go LIVE the
            # moment only its FIRST region closes -- "polls have closed in
            # {state}" would be flatly wrong while a later region is still
            # voting, so disclose the split instead of overstating it.
            still_open = [
                r for r in calendar_service.region_closes_et(today, pcs)
                if r["close_et"] > now_et
            ]
            if still_open:
                open_text = ", ".join(
                    f"{r['label'] or 'part of the state'} until {_format_et_time(r['close_et'])} ET"
                    for r in still_open
                )
                text = f"POLLS CLOSED: Results beginning in parts of {state.name} — voting continues in {open_text}"
            else:
                text = f"POLLS CLOSED: Polls have closed in {state.name}"
            polls_closed_items.append({
                "id": f"polls-closed-{state_fips}",
                "kind": "polls_closed",
                "is_key": is_key,
                "interrupt": False,
                "text": text,
            })
    return election_today_items, polls_closed_items


def _headline_items(
    db: Session, now_et: datetime, *, countries: list[str] | None = None, limit: int = HEADLINE_LIMIT, skip: re.Pattern | None = None,
) -> list[dict]:
    """Real, cited headlines (see Headline's own docstring — hand-curated,
    never a live feed) within the lookback window, newest first.

    countries=None (the world ticker's own call — see build_world_ticker_
    items) means every real country on file, the US included; the US
    ticker (build_ticker_items) always passes countries=["United States"]
    so the international rows added for the world ticker never bleed into
    it.
    """
    cutoff = now_et.date() - timedelta(days=HEADLINE_LOOKBACK_DAYS)
    query = db.query(Headline).filter(Headline.published_at >= cutoff)
    if countries is not None:
        query = query.filter(Headline.country.in_(countries))
    rows = _current_headlines(query.order_by(Headline.published_at.desc()).all(), now_et, countries)
    rows = [row for row in rows if not (skip and skip.search(row.headline))]          # before grouping, so a skipped report cannot speak for a story
    headlines = _balanced(_one_per_story(rows, now_et), limit)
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
    headlines = _headline_items(db, now_et, countries=["United States"], limit=HEADLINE_LIMIT, skip=_POLL_STORY)
    return _order_items(results, polls_closed, election_today, headlines)


def build_world_ticker_items(db: Session, now_utc: datetime) -> list[dict[str, Any]]:
    """The World Map's own ticker: real, cited election-news headlines
    scattered across every country on file rather than whichever are newest
    (which, with this app's US-heavy headline file, would be almost all US).
    Headlines are grouped by country and dealt out round-robin, each
    country's own newest first, with at most WORLD_US_HEADLINE_CAP US items
    so a little US news still appears. Deliberately headlines only, not this
    app's own live results/polls-closed/key-race-poll machinery
    (build_ticker_items' other item categories) -- those only exist for the
    US, and a "results" item for a country this app has no vote data for
    would be fabricated.
    """
    now_et = now_utc.astimezone(calendar_service.EASTERN)
    cutoff = now_et.date() - timedelta(days=WORLD_HEADLINE_LOOKBACK_DAYS)
    rows = _current_headlines((
        db.query(Headline)
        .filter(Headline.published_at >= cutoff)
        .order_by(Headline.published_at.desc(), Headline.id.desc())
        .all()
    ), now_et)
    by_country: dict[str, list[Headline]] = {}
    shown: set[str] = set()
    reports = []
    for h in rows:
        if h.source_url not in shown:                  # one report naming two countries is counted once
            shown.add(h.source_url)
            reports.append(h)
    for h in _one_per_story(reports, now_et):          # and so is one story told by several publishers, whichever countries it names
        by_country.setdefault(h.country, []).append(h)
    us = by_country.get("United States")
    if us is not None:
        by_country["United States"] = us[:WORLD_US_HEADLINE_CAP]
    # Countries with the most recent story first, so each "round" opens with
    # the freshest news.
    queues = sorted(by_country.values(), key=lambda q: q[0].published_at, reverse=True)
    picked: list[Headline] = []
    depth = 0
    while len(picked) < WORLD_HEADLINE_LIMIT and any(len(q) > depth for q in queues):
        for q in queues:
            if len(q) > depth and len(picked) < WORLD_HEADLINE_LIMIT:
                picked.append(q[depth])
        depth += 1
    return [
        {"id": f"headline-{h.id}", "kind": "headline", "is_key": False, "interrupt": False, "text": _world_headline_text(h)}
        for h in picked
    ]


def _world_headline_text(h: Headline) -> str:
    """A foreign headline that doesn't already name its country gets a
    "Country: " prefix, since on the world ticker a line like "Would anyone
    like to be the prime minister?" would otherwise be unplaceable. US
    headlines and headlines that mention the country are left untouched."""
    if h.country == "United States" or h.country.lower() in h.headline.lower():
        return h.headline
    return f"{h.country}: {h.headline}"


# Map keys (map_app.js's activeCountryMap) -> the Headline.country each uses.
COUNTRY_SCOPE_NAMES = {
    "uk": "United Kingdom", "hungary": "Hungary", "thailand": "Thailand", "nepal": "Nepal", "malta": "Malta",
    "denmark": "Denmark", "faroe": "Faroe Islands", "japan": "Japan", "barbados": "Barbados", "sweden": "Sweden",
    "russia": "Russia", "morocco": "Morocco", "antigua": "Antigua and Barbuda",
    "kazakhstan": "Kazakhstan", "israel": "Israel", "nz": "New Zealand", "germany": "Germany", "spain": "Spain", "taiwan": "Taiwan", "gambia": "The Gambia",
    "portugal": "Portugal", "iceland": "Iceland", "peru": "Peru", "colombia": "Colombia", "costarica": "Costa Rica",
    "brazil": "Brazil", "canada": "Canada", "serbia": "Serbia", "australia": "Australia", "france": "France", "italy": "Italy", "elsalvador": "El Salvador",
    "latvia": "Latvia", "bulgaria": "Bulgaria", "poland": "Poland", "slovakia": "Slovakia", "andorra": "Andorra", "slovenia": "Slovenia", "estonia": "Estonia", "mongolia": "Mongolia", "mexico": "Mexico", "uae": "United Arab Emirates", "greece": "Greece", "montenegro": "Montenegro", "fiji": "Fiji", "png": "Papua New Guinea", "angola": "Angola", "nigeria": "Nigeria", "lesotho": "Lesotho", "south_korea": "South Korea", "finland": "Finland", "burundi": "Burundi", "libya": "Libya", "kenya": "Kenya", "argentina": "Argentina", "guatemala": "Guatemala", "palestine": "Palestine", "kyrgyzstan": "Kyrgyzstan", "timor": "Timor-Leste", "switzerland": "Switzerland",
}
COUNTRY_HEADLINE_LIMIT = 15
COUNTRY_MIN_HEADLINES = 3                # below this, older dated stories top the country up
HEADLINES_PER_PUBLISHER = 6
COUNTRY_SCOPE_NAMES.update({
    'southsudan': 'South Sudan', 'uk_ni': 'United Kingdom',
    'canada_manitoba': 'Canada', 'canada_alberta': 'Canada',
    'canada_pei': 'Canada', 'canada_nwt': 'Canada',
})


def build_country_ticker_items(db: Session, now_utc: datetime, country_key: str) -> list[dict[str, Any]]:
    """The ticker for one non-US country's own map: only headlines about that
    country (election news and the political news shaping its elections),
    one per story, newest first, and never any other country's -- the US
    included. A country with fewer than COUNTRY_MIN_HEADLINES current stories is
    topped up with its newest older ones (up to election_news.ARCHIVE_DAYS), each
    shown with its date so it is never read as today's. An unknown key returns
    nothing rather than falling back to another scope."""
    from app.services import election_news

    country = COUNTRY_SCOPE_NAMES.get(country_key)
    if country is None:
        return []
    now_et = now_utc.astimezone(calendar_service.EASTERN)
    cutoff = now_et.date() - timedelta(days=election_news.ARCHIVE_DAYS)
    rows = _current_headlines((
        db.query(Headline)
        .filter(Headline.country == country, Headline.published_at >= cutoff)
        .order_by(Headline.published_at.desc(), Headline.id.desc())
        .all()
    ), now_et, [country], archive=True)

    def current(h):
        return election_news.fresh(h.headline, _published_moment(h), now_et)

    stories = _one_per_story(rows, now_et, preferred=current)
    chosen = _balanced([h for h in stories if current(h)], COUNTRY_HEADLINE_LIMIT)
    texts = [h.headline for h in chosen]
    for h in [h for h in stories if not current(h)][:max(0, COUNTRY_MIN_HEADLINES - len(chosen))]:
        chosen.append(h)
        texts.append(f"{h.published_at:%b} {h.published_at.day} · {h.headline}")
    return [
        {"id": f"headline-{h.id}", "kind": "headline", "is_key": False, "interrupt": False, "text": text}
        for h, text in zip(chosen, texts)
    ]


def _published_moment(row):
    return getattr(row, "moment", None) or row.published_at          # a hand-curated row carries a date only


def _one_per_story(rows: list, now_et: datetime, *, preferred=None) -> list:
    """One headline for each story (see story_grouping), however many publishers reported it."""
    from app.services import election_news

    return story_grouping.one_per_story(rows, election_news.read_rows(now_et), preferred)


def _balanced(stories: list, limit: int) -> list:
    """The newest `limit` stories, without one publisher filling the bar while others have news."""
    picked, held_back, per_source = [], [], {}
    for row in stories:
        per_source[row.source_name] = per_source.get(row.source_name, 0) + 1
        (picked if per_source[row.source_name] <= HEADLINES_PER_PUBLISHER else held_back).append(row)
    chosen = (picked + held_back)[:limit]
    return [row for row in stories if row in chosen]                   # back in newest-first order


def _current_headlines(rows, now, countries=None, *, archive=False):
    """Hand-curated and feed headlines still young enough to show, newest first (`archive`: also the older ones a thin country may use)."""
    from app.services import election_news

    retired = election_news.retired_urls()
    young_enough = election_news.usable if archive else election_news.fresh
    candidates = election_news.read_rows(now, countries) + list(rows)
    seen, result = set(), []
    for row in sorted(candidates, key=lambda h: (h.published_at, election_news._moment(_published_moment(h))), reverse=True):
        if countries is not None and row.country not in countries:
            continue
        key = (row.country, row.source_url)
        if key in seen or row.source_url in retired or not young_enough(row.headline, _published_moment(row), now):
            continue
        if election_news.overtaken_by_election(row.country, row.published_at, now.date()) or not election_news.about(row.headline, row.country):
            continue
        seen.add(key)
        result.append(row)
    return result
