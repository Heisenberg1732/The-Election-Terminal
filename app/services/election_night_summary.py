"""One authoritative election-night summary of a U.S. general-election contest (ELECTION_NIGHT_DISPLAY_AUDIT.md, stage 1).

The national Senate/governor map, a state's House-district overview and the Senate/House seat bars all need the same answer to "who is ahead, and has anyone been awarded this race?". They read it
from here, so they cannot disagree:

  * LEADING is the party with the most statewide votes in the latest accepted snapshots. It is not an award: a leader of an uncalled race is drawn as a light tint, and adds no seat.
  * CALLED means the program's own call policy (race_calling_service) has marked the race CALLED AND the latest accepted statewide snapshots name a winner. A race marked CALLED with no winner
    recorded stays unresolved (never a guessed winner); a later snapshot that withdraws a winner withdraws the call (the latest accepted state is recomputed, not remembered).
  * A seat is an Office, counted once however many Race rows (general, runoff) belong to it, and the non-voting D.C. delegate is excluded from the voting House balance.

Nothing here projects, forecasts or infers a call from the share of votes counted. All figures are read from stored results; polls and forecasts are never used.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased, joinedload

from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State
from app.services import calendar_service, runoff_states
from app.services.local_places import LOCAL_PLACE_FIPS
from app.services.polling_service import party_family

NON_VOTING_HOUSE_STATES = {"11"}          # the D.C. delegate: its contest keeps its own map/result page but is not one of the 435 voting seats


def latest_statewide_by_race(db: Session, race_ids: Iterable[int], *, every_year: bool = False) -> dict[int, list[ResultSnapshot]]:
    """The single most authoritative statewide snapshot per candidate for each race, in one query (the same ranking as race_calling_service.statewide_latest_snapshots, for many races)."""
    ids = sorted(set(race_ids))
    out: dict[int, list[ResultSnapshot]] = {rid: [] for rid in ids}
    if not ids:
        return out
    from app.services.snapshot_selection import authority_order
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        keys = (select(ResultSnapshot.race_id, ResultSnapshot.candidate_id)
            .where(ResultSnapshot.race_id.in_(chunk), ResultSnapshot.county_fips.is_(None))
            .distinct().subquery())
        provider_row = aliased(ResultSnapshot)
        provider = (select(provider_row.source_provider)
            .where(provider_row.race_id == keys.c.race_id, provider_row.county_fips.is_(None))
            .order_by(provider_row.is_final.desc(), provider_row.timestamp.desc(), provider_row.id.desc())
            .limit(1).correlate(keys).scalar_subquery())
        # Keep the same general-election provider roster and authority rules,
        # but read one indexed row per candidate instead of ranking history.
        tip = (select(ResultSnapshot.id).join(Race, Race.id == ResultSnapshot.race_id)
            .where(ResultSnapshot.race_id == keys.c.race_id,
                ResultSnapshot.candidate_id == keys.c.candidate_id, ResultSnapshot.county_fips.is_(None),
                or_(Race.election_type != ElectionType.GENERAL, provider.is_(None), ResultSnapshot.source_provider == provider))
            .order_by(*authority_order(ResultSnapshot), ResultSnapshot.id.desc())
            .limit(1).correlate(keys).scalar_subquery())
        rows_for = db.query(ResultSnapshot).filter(ResultSnapshot.id.in_(select(tip).select_from(keys)))
        if every_year:                                                  # the join to Race above is otherwise limited to the request's year
            rows_for = rows_for.execution_options(all_election_years=True)
        for row in rows_for.all():
            out[row.race_id].append(row)
    from app.services.georgia_results import official_candidate_ids, reviewed_race_ids
    reviewed = reviewed_race_ids(out)
    # Held so that each roster lookup below finds its race and office in the session instead of asking for them one at a time.
    held = db.query(Race).options(joinedload(Race.office)).filter(Race.id.in_(reviewed)).all() if reviewed else []
    rosters = {race_id: official_candidate_ids(race_id, db) for race_id in reviewed}
    mixed = [race_id for race_id, roster in rosters.items() if roster is not None and any(row.source_provider != 'GeorgiaResultsProvider' for row in out[race_id])]
    replaced = _georgia_statewide(db, mixed)
    for race_id, roster in rosters.items():
        if roster is not None:
            source = replaced[race_id] if race_id in replaced else out[race_id]
            out[race_id] = [row for row in source if row.candidate_id in roster]
    del held
    return out


def _georgia_statewide(db: Session, race_ids: list[int]) -> dict[int, list[ResultSnapshot]]:
    """race_calling_service.statewide_latest_snapshots for many reviewed Georgia races at once: the state's own rows only (the caller applies each roster)."""
    out: dict[int, list[ResultSnapshot]] = {rid: [] for rid in race_ids}
    if not race_ids:
        return out
    from app.services.reviewed_candidate_aliases import deduplicate_snapshots
    from app.services.snapshot_selection import authority_order
    mine = (ResultSnapshot.county_fips.is_(None), ResultSnapshot.source_provider == 'GeorgiaResultsProvider')
    keys = (select(ResultSnapshot.race_id, ResultSnapshot.candidate_id).where(ResultSnapshot.race_id.in_(race_ids), *mine).distinct().subquery())
    tip = (select(ResultSnapshot.id).where(ResultSnapshot.race_id == keys.c.race_id, ResultSnapshot.candidate_id == keys.c.candidate_id, *mine)
           .order_by(*authority_order(ResultSnapshot)).limit(1).correlate(keys).scalar_subquery())
    for row in deduplicate_snapshots(db.query(ResultSnapshot).filter(ResultSnapshot.id.in_(select(tip).select_from(keys))).all()):
        out[row.race_id].append(row)
    return out


@dataclass(frozen=True)
class RaceSummary:
    race_id: int
    phase: str                          # upcoming | awaiting | live | called | unavailable
    has_votes: bool
    tied: bool
    leading_party: str | None           # DEM | REP | OTHER (a party family) of the vote leader; None for a tie or no returns
    called_candidate_id: int | None
    called_party: str | None
    call_basis: str | None
    source_as_of: str | None
    revision: str
    previous_party: str | None = None   # DEM | REP | OTHER: the party that held the seat going in (Office.previous_party); None when unknown
    flipped: bool = False               # an ACCEPTED call went to a different party family than the one that held the seat; a lead alone is never a flip
    runoff_date: str | None = None      # ISO date of the runoff this race is certain to go to (a majority-or-runoff rule nobody can still meet); None otherwise
    rcv_pending: bool = False           # certain to be decided by ranked-choice tabulation (Alaska): nobody can still win a first-choice majority

    def as_json(self, election_year: int, election_type: str) -> dict:
        return {"race_id": self.race_id, "election_year": election_year, "election_type": election_type, "phase": self.phase, "has_votes": self.has_votes, "tied": self.tied,
                "leading_party": self.leading_party, "called_candidate_id": self.called_candidate_id, "called_party": self.called_party, "call_basis": self.call_basis,
                "source_as_of": self.source_as_of, "revision": self.revision,
                "previous_party": self.previous_party, "flipped": self.flipped, "runoff_date": self.runoff_date, "rcv_pending": self.rcv_pending}


def accepted_winner(snapshots: list[ResultSnapshot]):
    """The candidate id the latest accepted statewide snapshots name as winner, or None. When a correction left an older winner flag on another candidate, the most recently recorded one wins;
    a candidate whose own latest snapshot no longer carries the flag is not a winner."""
    winners = [s for s in snapshots if s.winner]
    if not winners:
        return None
    return max(winners, key=lambda s: (s.timestamp is not None, s.timestamp or datetime.min)).candidate_id


def called_winner(snapshots: list[ResultSnapshot], source_winner: int | None = None):
    """The winner of a CALLED race: the candidate the newest statewide rows flag, else (a newer feed that makes no calls) the candidate a source flagged in an earlier batch --
    but only while that candidate is still the sole vote leader in the numbers shown."""
    flagged = accepted_winner(snapshots)
    if flagged is not None or source_winner is None:
        return flagged
    if any(s.winner is not None for s in snapshots):
        return None                                                    # a feed that DOES flag winners and flags none: that call was withdrawn, not merely unrecorded
    voted = [s for s in snapshots if s.votes is not None and s.votes > 0]
    if not voted:
        return None
    top = max(s.votes for s in voted)
    leaders = [s for s in voted if s.votes == top]
    return source_winner if len(leaders) == 1 and leaders[0].candidate_id == source_winner else None


def party_families(db: Session, race_ids: Iterable[int]) -> dict[int, dict[int, str]]:
    """{race id: {candidate id: DEM|REP|OTHER}} in one query."""
    ids = sorted(set(race_ids))
    out: dict[int, dict[int, str]] = {rid: {} for rid in ids}
    for start in range(0, len(ids), 500):
        for cid, rid, party in db.query(Candidate.id, Candidate.race_id, Candidate.party).filter(Candidate.race_id.in_(ids[start:start + 500])):
            out[rid][cid] = party_family(party)
    return out


SEAT_FACTS_YEAR = 2026            # Office.previous_party records the holder going into the 2026 election; later years work it out below
_SENATE_CLASS = {4: "II", 0: "III", 2: "I"}            # year % 6 of a class's regular election: 2026, 2028, 2030


def _same_seat(earlier: Race, race: Race) -> bool:
    """One Senate Office row carries both of a state's seats, so an earlier race counts only when it was for this one. Every other office row is one seat."""
    if race.office.type != OfficeType.SENATE:
        return True
    if race.is_special:
        return False                                                        # which seat a later special fills is not recorded: never guessed
    first = earlier.election_date.year == SEAT_FACTS_YEAR          # 2026 marks its specials (Ohio, Florida) on the office, and records which class was up there
    if not (earlier.is_special or (first and earlier.office.is_special_election)):
        return (race.election_date.year - earlier.election_date.year) % 6 == 0
    return first and earlier.office.senate_class == _SENATE_CLASS.get(race.election_date.year % 6)


def parties_going_in(db: Session, races: list[Race]) -> dict[int, str]:
    """{race id: DEM|REP|OTHER} -- the party holding each seat going into a race after 2026, the baseline for calling a result a flip (general elections and their runoffs
    alike). The winner of the seat's latest decided general election before this year (its runoff, when it had one); else the party of the sitting member as marked on this
    year's candidates for it. A race with neither is left out: no flip is claimed. All years are read, whatever year the request is scoped to."""
    if not races:
        return {}
    offices = sorted({r.office_id for r in races})
    every: list[Race] = []
    for start in range(0, len(offices), 500):
        every += db.query(Race).options(joinedload(Race.office)).execution_options(all_election_years=True).filter(Race.office_id.in_(offices[start:start + 500])).all()
    by_office: dict[int, list[Race]] = {}
    for r in every:
        by_office.setdefault(r.office_id, []).append(r)

    before: dict[int, list[Race]] = {}                                      # race id -> the general(s) that last filled its seat
    for race in races:
        earlier = [r for r in by_office.get(race.office_id, []) if r.election_type == ElectionType.GENERAL
                   and r.election_date.year < race.election_date.year and _same_seat(r, race)]
        if earlier:
            last = max(r.election_date.year for r in earlier)
            group = [r for r in earlier if r.election_date.year == last]
            group = [r for r in group if r.is_runoff] or group
            group = [r for r in group if not r.is_special] or group
            before[race.id] = [r for r in group if r.status == RaceStatus.CALLED]

    decided = [r.id for group in before.values() for r in group]
    snaps = latest_statewide_by_race(db, decided, every_year=True) if decided else {}
    flagged = source_called_winners(db, decided) if decided else {}
    families = party_families(db, decided) if decided else {}
    out: dict[int, str] = {}
    for rid, group in before.items():
        won = {families.get(r.id, {}).get(called_winner(snaps.get(r.id, []), flagged.get(r.id))) for r in group} - {None}
        if len(won) == 1:
            out[rid] = won.pop()

    unknown = [r for r in races if r.id not in out]
    if unknown:                                                             # an open seat: neither an earlier contest here nor the sitting member on the ballot
        cycle = {r.id: (r.office_id, r.election_date.year, r.is_special) for r in every}
        wanted = {(u.office_id, u.election_date.year, u.is_special) for u in unknown}
        ids = [r.id for r in every if cycle[r.id] in wanted]
        sitting: dict[tuple, set[str]] = {}
        for start in range(0, len(ids), 500):
            for rid, party in db.query(Candidate.race_id, Candidate.party).filter(Candidate.race_id.in_(ids[start:start + 500]), Candidate.incumbent.is_(True)):
                sitting.setdefault(cycle[rid], set()).add(party_family(party))
        for u in unknown:
            held = sitting.get((u.office_id, u.election_date.year, u.is_special), set()) - {None}
            if len(held) == 1:
                out[u.id] = held.pop()
            elif not held and u.office.state_fips in LOCAL_PLACE_FIPS and u.office.previous_party:
                out[u.id] = party_family(u.office.previous_party)          # a city's file states who holds the mayoralty (ingestion/load_local_election.py)
    return out


def holder_party(db: Session, race: Race) -> str | None:
    """The party holding `race`'s seat going in: the 2026 record, or (later years) parties_going_in."""
    if race.election_date.year <= SEAT_FACTS_YEAR:
        prior = race.office.previous_party
        return party_family(prior) if prior else None
    return parties_going_in(db, [race]).get(race.id)


def summarize_race(race: Race, snapshots: list[ResultSnapshot], effective: RaceStatus, parties: dict[int, str], source_winner: int | None = None,
                   holder: str | None = None) -> RaceSummary:
    """`source_winner`: the candidate a source flagged winner in an earlier batch, for a CALLED race whose newest feed flags none (see source_called_winners).
    `holder`: for a race after 2026, the party holding the seat going in (parties_going_in)."""
    voted = [s for s in snapshots if s.votes is not None and s.votes > 0]
    has_votes = bool(voted)
    leading, tied = None, False
    if voted:
        top = max(s.votes for s in voted)
        leaders = [s for s in voted if s.votes == top]
        tied = len(leaders) > 1
        if not tied:
            leading = parties.get(leaders[0].candidate_id, "OTHER")
    called_id = called_winner(snapshots, source_winner) if effective == RaceStatus.CALLED else None
    called_party = parties.get(called_id, "OTHER") if called_id is not None else None
    if effective == RaceStatus.UPCOMING:
        phase = "upcoming"
    elif effective == RaceStatus.CALLED:
        phase = "called" if called_id is not None else ("live" if has_votes else "awaiting")
    else:
        phase = "live" if has_votes else "awaiting"
    as_of = max((s.timestamp for s in snapshots if s.timestamp), default=None)
    prior_party = getattr(race.office, "previous_party", None) if race.election_date.year <= SEAT_FACTS_YEAR else holder
    previous = party_family(prior_party) if prior_party else None
    if called_id is not None and _winner_party_unstated(race, called_id):
        previous = None
    flipped = bool(phase == "called" and called_party and previous and called_party != previous)
    digest = hashlib.sha1(repr((race.id, phase, called_id, tied, previous, flipped, sorted((s.candidate_id, s.votes, bool(s.winner)) for s in snapshots))).encode()).hexdigest()[:12]
    return RaceSummary(race.id, phase, has_votes, tied, leading, called_id, called_party, race.call_basis.value if race.call_basis else None,
                       as_of.isoformat() if as_of else None, digest, previous, flipped, _runoff_date(race, snapshots, phase), _rcv_pending(race, snapshots, phase))


def _winner_party_unstated(race: Race, candidate_id: int) -> bool:
    """A city winner whose own party no source states is neither a hold nor a flip."""
    if getattr(race.office, "state_fips", None) not in LOCAL_PLACE_FIPS:
        return False
    return next((c.party for c in race.candidates if c.id == candidate_id), None) in (None, "NP")


def _rcv_pending(race: Race, snapshots: list[ResultSnapshot], phase: str) -> bool:
    """True when a ranked-choice race (runoff_states.GENERAL_RCV_RACES) with returns cannot be won outright any more, so its tabulation will decide it."""
    if phase not in ("live", "awaiting") or race.is_rcv or race.office.state is None:
        return False
    if not runoff_states.general_uses_rcv(race.office.state.abbr, race.office.type, race.election_date):
        return False
    from app.services import race_calling_service

    votes = [s.votes for s in snapshots if s.votes is not None]
    final = bool(snapshots) and all(s.is_final for s in snapshots)
    return race_calling_service.is_majority_unreachable(votes, race_calling_service._majority_pct_reporting(snapshots), final)


def _runoff_date(race: Race, snapshots: list[ResultSnapshot], phase: str) -> str | None:
    """The runoff date when a majority-or-runoff rule (runoff_states.GENERAL_RUNOFF_DATES) can no longer be met by anyone in this race, else None. Only for a race with returns that has not been won outright."""
    if race.office.state is None or phase == "called":
        return None
    if race.is_runoff:                                                      # the runoff election itself, built from the first round: still to be decided
        if phase != "upcoming":                                             # once its polls close it is counted like any election (green, then the leader's tint): no runoff stripe
            return None
        is_built = any(k[0] == race.office.state.abbr and k[1] == race.office.type.value and v == race.election_date for k, v in runoff_states.GENERAL_RUNOFF_DATES.items())
        return race.election_date.isoformat() if is_built else None
    if phase not in ("live", "awaiting"):
        return None
    on = runoff_states.general_runoff_date(race.office.state.abbr, race.office.type, race.election_date)
    if on is None:
        return None
    from app.services import race_calling_service                        # imported here: race_calling_service itself pulls in modules that import this one

    votes = [s.votes for s in snapshots if s.votes is not None]
    final = bool(snapshots) and all(s.is_final for s in snapshots)
    unreachable = race_calling_service.is_majority_unreachable(votes, race_calling_service._majority_pct_reporting(snapshots), final)
    return on.isoformat() if unreachable else None


def source_called_winners(db: Session, race_ids: Iterable[int]) -> dict[int, int]:
    """{race id: candidate id} -- for each race, the candidate its most recent winner-flagged statewide row names (a source's own call from an earlier batch)."""
    ids = sorted(set(race_ids))
    out: dict[int, int] = {}
    for start in range(0, len(ids), 200):
        rows = (db.query(ResultSnapshot.race_id, ResultSnapshot.candidate_id, ResultSnapshot.timestamp)
                .filter(ResultSnapshot.race_id.in_(ids[start:start + 200]), ResultSnapshot.county_fips.is_(None), ResultSnapshot.winner.is_(True))
                .order_by(ResultSnapshot.timestamp.asc()))
        for race_id, candidate_id, _ in rows:                      # ascending, so the last one written for a race is the newest
            out[race_id] = candidate_id
    return out


def summaries_for(db: Session, races: list[Race], poll_closes_for: "callable", now: datetime) -> dict[int, RaceSummary]:
    """A summary per race. `poll_closes_for(race)` supplies the poll-close rows that govern it (the state's, or one district's). Upcoming races skip the snapshot query entirely."""
    effective = {r.id: calendar_service.effective_status(r, poll_closes_for(r), now) for r in races}
    active = [rid for rid, e in effective.items() if e != RaceStatus.UPCOMING]
    snaps = latest_statewide_by_race(db, active)
    families = party_families(db, active)
    # Only a called race whose newest feed names no winner needs the earlier flag: a handful of races, not all of them.
    unflagged = [rid for rid in active if effective[rid] == RaceStatus.CALLED and accepted_winner(snaps.get(rid, [])) is None]
    earlier = source_called_winners(db, unflagged) if unflagged else {}
    holders = parties_going_in(db, [r for r in races if r.election_date.year > SEAT_FACTS_YEAR and effective[r.id] == RaceStatus.CALLED])    # only a called race can flip
    return {r.id: summarize_race(r, snaps.get(r.id, []), effective[r.id], families.get(r.id, {}), earlier.get(r.id), holders.get(r.id)) for r in races}


def displayed_general(races: list[Race]) -> list[Race]:
    """The general-election contests that decide a seat: GENERAL, with a decided/pending runoff superseding its first round for the same office. A nonpartisan city's first round stands
    for its seat until a runoff has candidates."""
    kept = calendar_service.without_empty_runoffs(races)
    general = [r for r in kept if r.election_type == ElectionType.GENERAL]
    runoffs_held = {(r.office_id, r.election_date.year) for r in general}
    general += [r for r in kept if calendar_service.is_city_first_round(r) and (r.office_id, r.election_date.year) not in runoffs_held]
    by_office: dict[int, list[Race]] = {}
    for r in general:
        by_office.setdefault(r.office_id, []).append(r)
    out = []
    for group in by_office.values():
        # A legislative seat can have a regular full term and an unexpired-term
        # special on the same ballot (Arkansas HD8 in 2026). The next chamber
        # counts the full term once; the special remains selectable separately.
        if len(group) > 1 and any(r.is_special for r in group) and group[0].office.type.value in {"STATE_LEG_UPPER", "STATE_LEG_LOWER", "STATE_HOUSE"}:
            regular = [r for r in group if not r.is_special]
            if regular:
                group = regular
        runoffs = [r for r in group if r.is_runoff]
        out.extend(runoffs or group)
    return out


def combine(summaries: list[RaceSummary]) -> dict | None:
    """One answer for a place with several contests (a state with a regular and a special Senate race). They are combined only when they AGREE; otherwise the place is `mixed` (drawn neutral, and
    each race's own summary is still exposed). Never an average of two separate races' vote shares."""
    if not summaries:
        return None
    if len(summaries) == 1:
        return summaries[0].as_json(0, "GENERAL") | {"races": None}
    phases = {s.phase for s in summaries}
    called = {s.called_party for s in summaries}
    leading = {s.leading_party for s in summaries}
    if len(phases) == 1 and len(called) == 1 and len(leading) == 1:
        merged = summaries[0].as_json(0, "GENERAL")
        merged["flipped"] = all(s.flipped for s in summaries)
        merged["previous_party"] = summaries[0].previous_party if len({s.previous_party for s in summaries}) == 1 else None
        merged["runoff_date"] = summaries[0].runoff_date if len({s.runoff_date for s in summaries}) == 1 else None
        merged["rcv_pending"] = summaries[0].rcv_pending if len({s.rcv_pending for s in summaries}) == 1 else False
    else:
        merged = summaries[0].as_json(0, "GENERAL") | {"phase": "mixed", "leading_party": None, "called_party": None, "called_candidate_id": None, "tied": False,
                                                       "has_votes": any(s.has_votes for s in summaries), "flipped": False, "previous_party": None, "runoff_date": None, "rcv_pending": False}
    merged["revision"] = hashlib.sha1("|".join(sorted(s.revision for s in summaries)).encode()).hexdigest()[:12]
    merged["races"] = [{"race_id": s.race_id, "phase": s.phase, "leading_party": s.leading_party, "called_party": s.called_party} for s in summaries]
    return merged


def pending_general_runoffs(db: Session, now: datetime) -> int:
    """How many seats (offices) are certain to go to a runoff and have not been decided: a first round nobody can still win outright, or a built runoff election not yet called. Louisiana's
    2026 U.S. House races today (runoff_states.GENERAL_RUNOFF_DATES); 0 everywhere else."""
    wanted = {(abbr, OfficeType(office_type)) for abbr, office_type, _ in runoff_states.GENERAL_RUNOFF_DATES}
    rows = (db.query(Office, State.abbr).join(State, State.fips == Office.state_fips)
            .filter(State.abbr.in_(sorted({a for a, _ in wanted})), Office.type.in_(sorted({t for _, t in wanted}, key=str))).all())
    offices = [office for office, abbr in rows if (abbr, office.type) in wanted]
    if not offices:
        return 0
    by_office: dict[int, list[Race]] = {o.id: [] for o in offices}
    for race in (db.query(Race).options(joinedload(Race.office).joinedload(Office.state))
                 .filter(Race.office_id.in_(list(by_office))).all()):
        by_office[race.office_id].append(race)
    races = [r for group in by_office.values() for r in displayed_general(group)]
    if not races:
        return 0
    closes: dict[str, list] = {}
    for row in db.query(calendar_service.PollClose).filter(calendar_service.PollClose.state_fips.in_(sorted({o.state_fips for o in offices}))).all():
        closes.setdefault(row.state_fips, []).append(row)
    summaries = summaries_for(db, races, lambda r: closes.get(r.office.state_fips, []), now)
    return len({r.office_id for r in races if summaries[r.id].runoff_date and summaries[r.id].phase != "called"})


# ---- the seat bars ---------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SeatAccounting:
    seats: int                           # eligible voting seats contested this cycle (each Office once)
    called_dem: int
    called_rep: int
    called_other: int
    unresolved: int
    revision: str


def seat_accounting(db: Session, office_type: OfficeType) -> SeatAccounting:
    """Seats awarded so far for the chamber: each eligible seat counted once, from the latest accepted call. A race whose call lacks a recorded winner stays unresolved."""
    q = db.query(Race).join(Office, Race.office_id == Office.id).filter(Office.type == office_type, Race.election_type == ElectionType.GENERAL)
    if office_type == OfficeType.HOUSE:
        q = q.filter(Office.state_fips.notin_(NON_VOTING_HOUSE_STATES))
    races = q.all()
    seats = displayed_general(races)
    called = [r for r in seats if r.status == RaceStatus.CALLED]
    snaps = latest_statewide_by_race(db, [r.id for r in called])
    dem = rep = other = 0
    keys = []
    candidates = party_families(db, [r.id for r in called])
    earlier = source_called_winners(db, [r.id for r in called if accepted_winner(snaps.get(r.id, [])) is None])
    for race in called:
        winner = called_winner(snaps.get(race.id, []), earlier.get(race.id))
        if winner is None:
            continue                                                       # CALLED with no recorded winner: a reconciliation gap, never a guessed seat
        family = candidates[race.id].get(winner, "OTHER")
        dem += family == "DEM"
        rep += family == "REP"
        other += family == "OTHER"
        keys.append((race.id, winner))
    total = len({r.office_id for r in seats})
    awarded = dem + rep + other
    revision = hashlib.sha1(repr(sorted(keys)).encode()).hexdigest()[:12]
    return SeatAccounting(total, dem, rep, other, total - awarded, revision)
