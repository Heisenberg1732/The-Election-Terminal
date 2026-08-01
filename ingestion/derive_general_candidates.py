"""Derive GENERAL election candidate rosters from decided PRIMARY races.

Once a party's primary for an office has a sourced, final winner — or, for a
race that went to a runoff, once the runoff itself has a sourced final
winner — that person becomes (or updates) a Candidate row on the office's
GENERAL race. A blanket/jungle primary (California's top-two, Alaska's
top-four) works the same way off the `advanced` flag instead of `winner`,
since there's no single-party nominee to wait for.

Per CLAUDE.md, nothing here is hardcoded — every candidate placed on a
GENERAL race is copied from an already-sourced PRIMARY ResultSnapshot.
Third-party/independent general candidates who never went through one of
our tracked primaries (most minor parties nominate by convention or
petition, not a primary this app models) are NOT invented here — load them
separately via ingestion/races_candidates.csv, sourced and cited like any
other candidate.

Safe to re-run any time (e.g. after a fresh civicAPI pull, or as more
primaries/runoffs get called): only INSERTS a candidate if no row with that
name already exists in the GENERAL race, and never touches an existing
row's `withdrawn` flag — so a manually-recorded withdrawal (races_candidates
.csv's `withdrawn` column) survives repeated runs instead of being
resurrected.

Usage:
  python -m ingestion.derive_general_candidates
  python -m ingestion.derive_general_candidates --dry-run
"""
from __future__ import annotations

import argparse
from datetime import date

from app.db import SessionLocal, init_db
from app.models.election import (
    Candidate,
    ElectionType,
    Office,
    OfficeType,
    PollClose,
    Race,
    ResultSnapshot,
)

# Federal Election Day is fixed by law (the Tuesday after the first Monday
# in November) — not a guess specific to any one state's data.
GENERAL_ELECTION_DATE = date(2026, 11, 3)


def _is_blanket_primary(race: Race) -> bool:
    """Same detection as routes_map._is_blanket_primary: no fixed party on
    the race at all (ingestion always sets a specific party for ordinary or
    runoff primaries, so Race.party is only ever None for a genuine
    blanket/jungle primary), with more than one candidate to rule out the
    degenerate single-candidate case. Deliberately does not require the
    candidates to span more than one real party — a blanket primary can
    legitimately send two candidates of the same party to the general."""
    if race.party is not None:
        return False
    return len(race.candidates) > 1


def _final_statewide(db, race_id: int, flag_column: str, limit: int | None) -> list[ResultSnapshot]:
    """Distinct candidates with a sourced, final statewide `flag_column`
    (winner or advanced) True result in this race, best (highest vote
    share) row per candidate. `limit` caps how many distinct candidates come
    back, sorted by vote share — pass 1 for a normal party primary/runoff
    (which should only ever produce one true nominee; this also protects
    against a known data wrinkle where the same real person appears under
    two slightly different name spellings from different sources) or None
    for a blanket primary, where more than one candidate genuinely advances.
    """
    rows = (
        db.query(ResultSnapshot)
        .filter(
            ResultSnapshot.race_id == race_id,
            ResultSnapshot.county_fips.is_(None),
            ResultSnapshot.is_final.is_(True),
            getattr(ResultSnapshot, flag_column).is_(True),
        )
        .all()
    )
    best_by_candidate: dict[int, ResultSnapshot] = {}
    for s in rows:
        cur = best_by_candidate.get(s.candidate_id)
        if cur is None or (s.vote_pct or -1) > (cur.vote_pct or -1):
            best_by_candidate[s.candidate_id] = s
    ranked = sorted(
        best_by_candidate.values(), key=lambda s: s.vote_pct if s.vote_pct is not None else -1, reverse=True
    )
    return ranked[:limit] if limit is not None else ranked


def _ensure_general_poll_close(db, state_fips: str) -> None:
    """The Nov 3 general uses the same statutory poll-closing time(s) as
    this state's other 2026 elections — states set poll hours by statute,
    not per individual election — so reuse whatever's already been sourced
    for this state's election calendar rather than inventing a new time.
    """
    existing = (
        db.query(PollClose)
        .filter(PollClose.state_fips == state_fips, PollClose.election_date == GENERAL_ELECTION_DATE)
        .first()
    )
    if existing is not None:
        return
    template_rows = db.query(PollClose).filter(PollClose.state_fips == state_fips).all()
    seen_regions: set[str | None] = set()
    for tpl in template_rows:
        if tpl.region_label in seen_regions:
            continue
        seen_regions.add(tpl.region_label)
        db.add(PollClose(
            state_fips=state_fips,
            election_date=GENERAL_ELECTION_DATE,
            local_close_time=tpl.local_close_time,
            timezone=tpl.timezone,
            region_label=tpl.region_label,
            notes=(
                "Poll-close time inferred from this state's other 2026 election(s) — "
                "poll hours are set by statute, not per election."
            ),
        ))


def _ensure_general_race(db, office: Office) -> Race:
    race = (
        db.query(Race)
        .filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL, Race.is_runoff.is_(False))
        .first()
    )
    if race is not None:
        return race
    race = Race(
        office_id=office.id, election_type=ElectionType.GENERAL, party=None,
        election_date=GENERAL_ELECTION_DATE, is_runoff=False,
    )
    db.add(race)
    db.flush()
    _ensure_general_poll_close(db, office.state_fips)
    return race


def _upsert_candidate(db, race: Race, name: str, party: str, incumbent: bool) -> bool:
    existing = db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.name == name).first()
    if existing is not None:
        return False
    db.add(Candidate(race_id=race.id, name=name, party=party, incumbent=incumbent, withdrawn=False))
    return True


def derive(db, dry_run: bool) -> dict:
    stats = {"general_races_touched": 0, "candidates_added": 0}

    offices = db.query(Office).filter(Office.type.in_([
        OfficeType.SENATE, OfficeType.GOVERNOR, OfficeType.HOUSE,
        OfficeType.LIEUTENANT_GOVERNOR, OfficeType.ATTORNEY_GENERAL, OfficeType.SECRETARY_OF_STATE,
    ])).all()
    for office in offices:
        primaries = (
            db.query(Race)
            .filter(Race.office_id == office.id, Race.election_type == ElectionType.PRIMARY)
            .all()
        )
        if not primaries:
            continue

        winners: list[ResultSnapshot] = []

        blanket = [r for r in primaries if _is_blanket_primary(r)]
        if blanket:
            for race in blanket:
                winners.extend(_final_statewide(db, race.id, "advanced", limit=None))
        else:
            by_party: dict[str, list[Race]] = {}
            for r in primaries:
                if r.party is None:
                    continue
                by_party.setdefault(r.party, []).append(r)
            for party, races in by_party.items():
                # A runoff supersedes its first round for deciding the
                # nominee — the first round's own "winner" flags on a
                # runoff-bound race just mark who advanced, not who won.
                runoff = next((r for r in races if r.is_runoff), None)
                source_race = runoff if runoff is not None else next((r for r in races if not r.is_runoff), None)
                if source_race is None:
                    continue
                winners.extend(_final_statewide(db, source_race.id, "winner", limit=1))

        if not winners:
            continue

        if dry_run:
            names = ", ".join(f"{s.candidate.name} ({s.candidate.party})" for s in winners)
            print(f"  [dry-run] {office.state.abbr} {office.type.value}: general would include {names}")
            continue

        race = _ensure_general_race(db, office)
        stats["general_races_touched"] += 1
        for s in winners:
            if _upsert_candidate(db, race, s.candidate.name, s.candidate.party, s.candidate.incumbent):
                stats["candidates_added"] += 1

    if not dry_run:
        db.commit()
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Report what would change, write nothing")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        stats = derive(db, args.dry_run)
        if not args.dry_run:
            print(f"General races touched: {stats['general_races_touched']}; candidates added: {stats['candidates_added']}")
    finally:
        db.close()
