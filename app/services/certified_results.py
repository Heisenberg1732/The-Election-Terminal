"""Replaces election-night figures with a state's CERTIFIED returns, by itself.

certification.py only learns THAT an election was certified, and the results feeds read on election night mostly never publish the certified numbers,
so the figures held stayed at election night. Here the state's own certified file is read (ingestion/certified_readers.py, one reader per state),
each official contest is matched to the one race it can be, and its statewide and county totals are stored as final rows marked CERTIFIED_BASIS.
From then on live_updater writes nothing over them.

A contest is matched on the figures already held: every main candidate's surname must be printed in it, their certified total must be close to the
held one (late ballots can add up to a quarter; it may not fall by more than a tenth), and only one contest may fit. A race that cannot be matched keeps what it has and is listed as waiting; nothing is guessed.

`run_pass` is called by certification_updater every hour and looks at each (election date, state) once a day until every race there holds the
certified figures; it is never given up (a site that answers 403 is not asked again, and is listed by certification.report for loading by hand). Its state is in
data/certified_results_status.json and at /api/ops/certified-results. By hand: `python -m ingestion.certified_results`.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DATA_DIR
from app.models.election import CallBasis, County, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State

logger = logging.getLogger(__name__)

CERTIFIED_BASIS = "certified"
STATUS_PATH = DATA_DIR / "certified_results_status.json"
WATCH_FROM = date(2026, 11, 1)
FIRST_LOOK_AFTER = timedelta(days=8)          # no state certifies sooner
RECHECK = timedelta(hours=24)
MAX_STATES_PER_PASS = 3
NOT_VOTES = re.compile(r"^(blanks?|blank votes?|void|over ?votes?|under ?votes?|total( votes.*)?)$", re.I)
WRITE_IN = re.compile(r"write|scatter|all others", re.I)
MAY_SHRINK, MAY_GROW = 0.9, 1.25          # certified total against the figure held
_YES, _NO = ("yes", "for", "approve"), ("no", "against", "reject")
YES_NO = {**{word: _YES for word in _YES}, **{word: _NO for word in _NO}}
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


@dataclass
class Contest:
    title: str
    choices: dict[str, dict[str, int]]                 # as printed -> {county (or town) name: votes}
    source: str
    url: str
    statewide: dict[str, int] = field(default_factory=dict)      # the certified statewide figure where the county file is a vote or two off it
    elsewhere: dict[str, int] = field(default_factory=dict)      # votes of the statewide figure that belong to no county (Rhode Island's federal precincts)


@dataclass
class Held:
    candidate_id: int
    name: str
    votes: int
    winner: bool = False


@dataclass
class RaceFacts:
    race_id: int
    kind: str                                          # OfficeType value
    candidates: list[Held]
    units_held: int = 0


@dataclass
class Plan:
    race_id: int
    contest: str
    source: str
    totals: dict[int, int]
    counties: dict[str, dict[int, int]]


class NotMatched(Exception):
    pass


def fold(name: str) -> str:
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(county|parish)\b", "", text))


def words(name: str) -> list[str]:
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\([^)]*\)", " ", text)                  # "(DEM)", "(write-in)" are not part of a name
    return [w for w in re.sub(r"[^a-z ]", " ", text.replace("-", " ").replace("'", "")).split() if w not in SUFFIXES]


def county_index(db: Session, state_fips: str) -> dict[str, str]:
    return {fold(name): fips for fips, name in db.execute(select(County.fips, County.name).where(County.state_fips == state_fips)).all()}


def find_county(name: str, index: dict[str, str]) -> str:
    """The site's county (in New England, town) for a printed name, allowing "E. Bridgewater", "Saint Mary's" and a dropped or added "Town". A reader
    whose source numbers its counties may pass the FIPS code itself."""
    if re.fullmatch(r"\d{5,10}", name) and name in index.values():
        return name
    name = re.sub(r"^([NSEW])\. ", lambda m: {"N": "North ", "S": "South ", "E": "East ", "W": "West "}[m.group(1)], name.strip())
    key = fold(re.sub(r"\bSaint\b", "St.", name))
    for spelling in (key, key + "town", key.replace("town", ""), key + "bythesea", key.replace("bythesea", ""), fold(name)):
        if spelling in index:
            return index[spelling]
    raise NotMatched(f"no county called {name!r}")


def _fits(held: Held, label: str) -> bool:
    want, have = words(held.name), words(label)
    if not want or not have:
        return False
    if len(want) == 1 and want[0] in YES_NO:
        return have[0] in YES_NO[want[0]]
    return want[-1] in have


def _score(race: RaceFacts, choices: dict[str, dict[str, int]]) -> tuple[float, dict[str, Held]] | None:
    """How far the contest's totals are from the figures held, and which line is whose -- or None when it cannot be this race."""
    total = sum(c.votes for c in race.candidates)
    main = sorted((c for c in race.candidates if c.votes >= max(100, 0.02 * total) and not WRITE_IN.search(c.name) and not NOT_VOTES.match(c.name.strip())),
                  key=lambda c: -c.votes)
    if not main:
        return None
    taken: dict[str, Held] = {}
    score = 0.0
    for held in main:
        near = sorted((abs(sum(v.values()) / held.votes - 1), label) for label, v in choices.items()
                      if _fits(held, label) and MAY_SHRINK <= sum(v.values()) / held.votes <= MAY_GROW)
        if len(near) > 1:                        # two lines could be this person: a first name may decide, or a figure equal to the one held -- never "nearest"
            named = [(gap, label) for gap, label in near if words(held.name)[0] in words(label)]
            near = [(gap, label) for gap, label in near if gap == 0] if len([x for x in near if x[0] == 0]) == 1 else named
        if len(near) != 1 or near[0][1] in taken:
            return None
        taken[near[0][1]] = held
        score += near[0][0]
    return score / len(main), taken


def match(race: RaceFacts, contests: list[Contest], counties: dict[str, str]) -> Plan:
    fitting = []
    for contest in contests:
        choices = {label: v for label, v in contest.choices.items() if not NOT_VOTES.match(label.strip())}
        found = _score(race, choices)
        if found:
            fitting.append((found[0], len(fitting), contest, choices, found[1]))
    if not fitting:
        raise NotMatched("no official contest fits the figures held")
    fitting.sort(key=lambda f: f[:2])
    if len(fitting) > 1 and fitting[1][0] < fitting[0][0] * 3 + 0.002:
        raise NotMatched(f"two official contests fit: {fitting[0][2].title!r} and {fitting[1][2].title!r}")
    _, _, contest, choices, taken = fitting[0]

    for held in race.candidates:                       # the minor candidates and write-ins
        if held in taken.values() or not held.votes:
            continue
        near = sorted((abs(sum(v.values()) - held.votes), label) for label, v in choices.items()
                      if label not in taken and (_fits(held, label) or (WRITE_IN.search(held.name) and WRITE_IN.search(label))))
        if near:
            taken[near[0][1]] = held
    missing = [c.name for c in race.candidates if c.votes and c not in taken.values() and not NOT_VOTES.match(c.name.strip())]
    if missing:
        raise NotMatched(f"the official file has no line for {missing}")
    contest_total = sum(sum(v.values()) for v in choices.values())
    unclaimed = [label for label, v in choices.items() if label not in taken and not WRITE_IN.search(label) and sum(v.values()) > 0.02 * contest_total]
    if unclaimed:
        raise NotMatched(f"the site has nobody for {unclaimed}")

    table: dict[str, dict[int, int]] = {}
    for label, held in taken.items():
        for county, votes in choices[label].items():
            row = table.setdefault(find_county(county, counties), {})
            row[held.candidate_id] = row.get(held.candidate_id, 0) + votes
    ids = [held.candidate_id for held in taken.values()]
    table = {fips: {cid: row.get(cid, 0) for cid in ids} for fips, row in table.items()}
    if len(table) < race.units_held:
        raise NotMatched(f"the file covers {len(table)} counties and the site holds {race.units_held}")
    totals = {cid: sum(row[cid] for row in table.values()) for cid in ids}
    for label, held in taken.items():
        totals[held.candidate_id] += contest.elsewhere.get(label, 0)
    for label, held in taken.items():
        stated = contest.statewide.get(label)
        if stated is not None:
            if abs(stated - totals[held.candidate_id]) > 2:
                raise NotMatched(f"{label}: counties add to {totals[held.candidate_id]:,}, the certified total is {stated:,}")
            totals[held.candidate_id] = stated
    winners = {c.candidate_id for c in race.candidates if c.winner}
    if winners and race.kind != "BALLOT_MEASURE" and max(totals, key=totals.get) not in winners:      # a measure can lead and still fail (55% rules)
        raise NotMatched("the certified leader is not the called winner")
    return Plan(race.race_id, contest.title, contest.source[:160], totals, table)


# ---------- the database ----------

def is_certified(rows) -> bool:
    """True when any of these result rows is a certified one -- nothing read from a feed may then replace them."""
    return any(getattr(row, "reporting_basis", None) == CERTIFIED_BASIS for row in rows)


def has_certified_rows(db: Session, race_id: int) -> bool:
    return db.execute(select(ResultSnapshot.id).where(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.is_(None),
                                                      ResultSnapshot.reporting_basis == CERTIFIED_BASIS).limit(1)).first() is not None


def race_facts(db: Session, race: Race) -> RaceFacts | None:
    from app.services.race_calling_service import statewide_latest_snapshots
    latest = statewide_latest_snapshots(db, race.id)
    if not latest or any(row.votes is None for row in latest):
        return None
    names = {c.id: c.name for c in race.candidates}
    units = db.execute(select(ResultSnapshot.county_fips).where(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.isnot(None)).distinct()).all()
    return RaceFacts(race.id, race.office.type.value, [Held(r.candidate_id, names.get(r.candidate_id, ""), r.votes, bool(r.winner)) for r in latest], len(units))


def _winner(race: Race, rows: list[ResultSnapshot]) -> int | None:
    """Who the certified statewide rows elect, or None where the totals alone do not say (a runoff, a ranked count, a turnout rule)."""
    from app.services import race_calling_service as calls
    flagged = [r.candidate_id for r in rows if r.winner]
    if race.office.type == OfficeType.BALLOT_MEASURE:
        from app.services.ballot_measure_calls import decide
        decision = decide(race, rows)
        return decision.candidate_id if decision and decision.basis == CallBasis.PROVIDER_FINAL else None
    if len(flagged) == 1:
        return flagged[0]
    if (race.office.seats or 1) > 1 or calls._goes_to_runoff(race, rows):
        return None
    names = {c.id: c.name for c in race.candidates}
    people = sorted((r for r in rows if not WRITE_IN.search(names.get(r.candidate_id, ""))), key=lambda r: -r.votes)
    if not people or (len(people) > 1 and people[0].votes == people[1].votes):
        return None
    ranked = race.is_rcv or race.office.state.abbr in {"ME", "AK"}
    if ranked and people[0].votes * 2 <= sum(r.votes for r in rows):
        return None
    return people[0].candidate_id


def apply_plan(db: Session, race: Race, plan: Plan, now: datetime) -> int:
    """Stores the certified totals (only the figures not already stored), calls the race where they settle it, and commits. Returns rows added."""
    from app.services.race_calling_service import statewide_latest_snapshots
    previous = {r.candidate_id: r for r in statewide_latest_snapshots(db, race.id)}
    from app.services.certification import is_official_source
    held = {(r.county_fips, r.candidate_id): (r.votes, is_official_source(r.source_provider)) for r in db.query(ResultSnapshot).filter(
        ResultSnapshot.race_id == race.id, ResultSnapshot.reporting_basis == CERTIFIED_BASIS).order_by(ResultSnapshot.id)}
    new = []
    for fips, votes in [(None, plan.totals), *plan.counties.items()]:
        total = sum(votes.values())
        for cid, count in votes.items():
            if held.get((fips, cid)) == (count, True):          # an equal figure from anywhere unofficial is still replaced by the authority's row
                continue
            old = previous.get(cid) if fips is None else None
            new.append(ResultSnapshot(race_id=race.id, county_fips=fips, candidate_id=cid, votes=count, vote_pct=(count / total if total else 0.0),
                                      pct_reporting=1.0, timestamp=now, is_final=True, source_provider=plan.source, reporting_basis=CERTIFIED_BASIS,
                                      winner=old.winner if old else None, advanced=old.advanced if old else None))
    db.add_all(new)
    db.flush()
    latest = statewide_latest_snapshots(db, race.id)
    winner = _winner(race, latest)
    if winner is not None and {r.candidate_id for r in latest} == set(plan.totals):
        for row in latest:
            row.winner = row.candidate_id == winner
        if race.status != RaceStatus.CALLED or race.call_basis != CallBasis.PROVIDER_FINAL:
            race.status, race.call_basis = RaceStatus.CALLED, CallBasis.PROVIDER_FINAL
            race.called_at = race.called_at or now
    race.final_check_completed_at = race.final_check_completed_at or now
    db.commit()
    return len(new)


def preview(db: Session, race: Race, plan: Plan, label: str) -> list[str]:
    """One line for a race whose shown totals, winner or status would change, none for one that stays as it is."""
    from types import SimpleNamespace

    from app.services.race_calling_service import statewide_latest_snapshots
    latest = {r.candidate_id: r for r in statewide_latest_snapshots(db, race.id)}
    names = {c.id: c.name for c in race.candidates}
    said = [f"{names.get(cid)} {latest[cid].votes if cid in latest else '-'} -> {votes}" for cid, votes in plan.totals.items()
            if cid not in latest or latest[cid].votes != votes]
    after = [SimpleNamespace(candidate_id=cid, candidate_external_id=names.get(cid), county_fips=None, votes=votes, is_final=True, pct_reporting=1.0,
                             reporting_basis=CERTIFIED_BASIS, winner=latest[cid].winner if cid in latest else None) for cid, votes in plan.totals.items()]
    winner = _winner(race, after)
    called = [cid for cid, r in latest.items() if r.winner]
    if winner is not None and (race.status != RaceStatus.CALLED or called != [winner]):
        said.append(f"{race.status.value} -> CALLED, winner {names.get(winner)}")
    return [f"{label}: " + "; ".join(said)] if said else []


def state_races(db: Session, state: str, day: date) -> list[Race]:
    from app.services.ballot_measure_calls import registry
    reviewed = registry()                                  # measures listed twice and since retired are left as they are
    retired = [int(rid) for rid in {*reviewed.get("aliases", {}), *reviewed.get("excluded", {})}]
    return list(db.execute(select(Race).join(Office, Race.office_id == Office.id).join(State, Office.state_fips == State.fips).where(
        Race.id.notin_(retired),
        State.abbr == state, Race.election_date == day, Race.election_type == ElectionType.GENERAL,
        Office.type != OfficeType.HYPOTHETICAL_MARGIN,
        Office.type.notin_([OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER]),
    ).execution_options(all_election_years=True)).scalars().all())


def apply_state(db: Session, state: str, day: date, contests: list[Contest], now: datetime | None = None, *, write: bool = True,
                offices: frozenset[str] | None = None) -> dict:
    """Matches every statewide and U.S. House race of one state and date. Returns what was done and what still waits.
    `offices` limits a reader that waits for certification to the office types confirmed so far (None: every office)."""
    now = now or datetime.now(timezone.utc)
    done, waiting, changes, rows = [], [], [], 0
    counties: dict[str, str] | None = None
    used: dict[tuple[str, str], int] = {}
    for race in state_races(db, state, day):
        facts = race_facts(db, race)
        if facts is None:
            continue
        counties = county_index(db, race.office.state_fips) if counties is None else counties
        label = f"{race.id} {race.office.type.value} {race.office.district or race.office.title or ''}".strip()
        if offices is not None and race.office.type.value not in offices:
            waiting.append(f"{label}: this office is not yet recorded as certified")
            continue
        try:
            plan = match(facts, contests, counties)
            owner = (plan.contest, facts.kind)                       # a joint ticket is one contest for two offices
            if used.setdefault(owner, race.id) != race.id:
                raise NotMatched(f"{plan.contest!r} already belongs to race {used[owner]}")
        except NotMatched as exc:
            waiting.append(f"{label}: {exc}")
            continue
        changes += preview(db, race, plan, label)
        if write:
            rows += apply_plan(db, race, plan, now)
        done.append(label)
    return {"done": done, "waiting": waiting, "changes": changes, "rowsAdded": rows}


def due_states(db: Session, now: datetime, status: dict, readers: dict) -> list[tuple[date, str]]:
    query = (select(Race.election_date, State.abbr).join(Office, Race.office_id == Office.id).join(State, Office.state_fips == State.fips)
             .where(Race.election_type == ElectionType.GENERAL, Race.election_date >= WATCH_FROM, Race.election_date <= (now - FIRST_LOOK_AFTER).date())
             .distinct().execution_options(all_election_years=True))
    due = []
    for day, state in db.execute(query).all():
        reader = readers.get(state)
        if reader is None or not reader.covers(day):
            continue
        check = status.get(f"{day.isoformat()}:{state}", {})
        if check.get("refused") or (check.get("complete") and not check.get("waiting")):
            continue
        last = check.get("lastChecked")
        if last and now - datetime.fromisoformat(last) < RECHECK:
            continue
        due.append((day, state))
    return sorted(due, key=lambda item: (status.get(f"{item[0].isoformat()}:{item[1]}", {}).get("lastChecked") or "", item))


def run_pass(db: Session, now: datetime | None = None, *, readers: dict | None = None, fetcher=None, certified=None, status_path: Path | None = None) -> list[str]:
    """Reads the certified file of every state that is due and stores it. Returns the "date:state" keys where figures were stored."""
    from app.services import certification
    from app.services.certification import _read
    from ingestion import certified_readers
    from ingestion.atomic_write import atomic_write_json
    now = now or datetime.now(timezone.utc)
    readers = certified_readers.READERS if readers is None else readers
    status_path = status_path or STATUS_PATH
    status = _read(status_path)
    due = due_states(db, now, status, readers)[:MAX_STATES_PER_PASS]
    if not due:
        return []
    fetcher = fetcher or certified_readers.Fetcher()
    if certified is None:
        certified = certification.us_certifications(certification.load_registry(), certification.load_status())
    changed = []
    for day, state in due:
        key = f"{day.isoformat()}:{state}"
        reader = readers[state]
        before = status.get(key, {})
        entry = {"lastChecked": now.isoformat(timespec="seconds"), "quietReads": before.get("quietReads", 0)}
        try:
            if reader.needs_certification and (state, day.isoformat()) not in certified:
                entry["note"] = "waiting for the state to be recorded as certified"
            else:
                result = apply_state(db, state, day, reader.read(day, fetcher), now,
                                     offices=certified[(state, day.isoformat())] if reader.needs_certification else None)
                entry["quietReads"] = 0 if result["rowsAdded"] else entry["quietReads"] + 1
                # done only when nothing waits; a date with no race to match at all (every seat uncontested) is let go after two weeks
                entry.update(stored=len(result["done"]), waiting=result["waiting"],
                             complete=not result["waiting"] and (bool(result["done"]) or entry["quietReads"] >= 14))
                if result["rowsAdded"]:
                    changed.append(key)
                    logger.info("Certified results stored for %s: %d races, %d rows", key, len(result["done"]), result["rowsAdded"])
        except certified_readers.NotPublished as exc:
            entry["note"] = f"not published yet: {exc}"
        except Exception as exc:                        # one state's changed layout must not stop the others
            db.rollback()
            entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
            if getattr(getattr(exc, "response", None), "status_code", None) == 403:
                entry["refused"] = True                  # the site refuses this server: not asked again, and never worked around
            logger.warning("Certified results of %s could not be read", key, exc_info=True)
        status[key] = entry
        status_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(status_path, status)
    return changed
