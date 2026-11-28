"""Populate Poll/PollResponse rows from a curated reference source.

Per CLAUDE.md, this must be real, cited data — never generated or estimated
by this app. Each row is one (poll, candidate) pair; rows sharing the same
race + pollster + field_end_date + source_url are grouped back into a single
poll with multiple candidate responses. The "aggregate poll" shown in the UI
is just a plain average across a race's Poll rows, computed at read time
(see app/api/routes_map.py) — not stored here, so it can never drift from
the underlying polls.

Polls from a pollster with a campaign/party/PAC affiliation are included,
not excluded — house_effect_party/house_effect_pts (blank for the common
unaffiliated case) record that pollster's independently-measured partisan
lean, sourced from pollster-rating research (e.g. Silver Bulletin's mean-
reverted bias), not this app's own judgment. The aggregate endpoint uses
these were once used to correct each such poll; since 2026-10-23 they are only stored (the pollster's Poll Grading score carries its lean) -- see polling_service.py.

CSV columns (order doesn't matter, matched by header name): state_abbr,
office_type (SENATE|GOVERNOR|HOUSE|...), election_type (PRIMARY|GENERAL),
party (blank for general/nonpartisan), is_runoff (true/false, blank=false),
pollster, field_end_date (YYYY-MM-DD), sample_size (blank if unreported),
population (LV|RV|A, blank if unreported), source_url, candidate_name, pct
(0-1 fraction), house_effect_party (REP|DEM, blank if this pollster has no
known lean), house_effect_pts (0-1 fraction, blank if house_effect_party is
blank), plus two columns that are blank for almost every row and only
needed to disambiguate an otherwise-ambiguous match:
  - rcv_stage — blank for an ordinary poll; for a ranked-choice poll, FIRST_CHOICE for its first-choice shares and FINAL_ROUND for the after-reallocation shares (two sets of
    rows from the same survey, one per stage; they are averaged separately).
  - district — blank unless office_type is HOUSE (zero-padded, e.g. "06");
    every other office type has exactly one Office row per state.
  - race_election_date (YYYY-MM-DD) — a state can rarely have two races
    with the same office/election_type/party/is_runoff (e.g. a regular
    primary and a later special-election primary for the same seat, both
    PRIMARY/REP/non-runoff); this picks between them by election_date when
    that happens.

Re-running after adding rows is idempotent: a poll already loaded (matched
by race+pollster+field_end_date+source_url) has its responses replaced
rather than duplicated, so editing/re-fetching a row and re-running is safe.

Usage:
  python -m ingestion.load_polls [path/to/polls.csv]
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Poll, PollResponse, Race, State

DEFAULT_CSV = Path(__file__).resolve().parent / "polls.csv"


def parse_bool(s: str) -> bool:
    return (s or "").strip().lower() in ("true", "1", "yes")


def normalize_name(name: str) -> str:
    return "".join(ch.lower() for ch in name if ch.isalnum())


def main(csv_path: Path) -> None:
    init_db()
    db = SessionLocal()
    try:
        with open(csv_path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        # Group rows into one poll per (race key + pollster + field_end_date + source_url).
        polls: dict[tuple, list[dict]] = defaultdict(list)
        for row in rows:
            key = (
                row["state_abbr"], row["office_type"], row.get("district") or None, row["election_type"], row["party"] or None,
                parse_bool(row.get("is_runoff", "")), row["pollster"], row["field_end_date"], row["source_url"],
                row.get("race_election_date") or None, (row.get("rcv_stage") or "").strip().upper() or None,
            )
            polls[key].append(row)

        state_fips_by_abbr = {s.abbr: s.fips for s in db.query(State).all()}

        n_created, n_updated, n_skipped = 0, 0, 0
        errors = []

        for key, poll_rows in polls.items():
            abbr, office_type, district, election_type, party, is_runoff, pollster, field_end_date, source_url, race_election_date, rcv_stage = key
            if rcv_stage not in (None, "FIRST_CHOICE", "ROUND_1", "ROUND_2", "ROUND_3", "FINAL_ROUND"):
                errors.append(f"{abbr} {office_type} {pollster} {field_end_date}: rcv_stage must be FIRST_CHOICE, ROUND_1..ROUND_3 or FINAL_ROUND, got {rcv_stage!r}")
                continue
            state_fips = state_fips_by_abbr.get(abbr)
            if state_fips is None:
                errors.append(f"{abbr}: unknown state")
                continue

            office_q = db.query(Office).filter(Office.state_fips == state_fips, Office.type == OfficeType[office_type])
            if district:
                office_q = office_q.filter(Office.district == district)
            office_matches = office_q.all()
            if len(office_matches) > 1:
                errors.append(f"{abbr} {office_type}: {len(office_matches)} offices match — add district to disambiguate")
                continue
            office = office_matches[0] if office_matches else None
            if office is None:
                errors.append(f"{abbr} {office_type} {district or ''}: no such office")
                continue

            race_q = db.query(Race).filter(
                Race.office_id == office.id,
                Race.election_type == ElectionType[election_type],
                Race.party == party,
                Race.is_runoff.is_(is_runoff),
            )
            if race_election_date:
                race_q = race_q.filter(Race.election_date == date.fromisoformat(race_election_date))
            matches = race_q.all()
            if len(matches) > 1:
                errors.append(
                    f"{abbr} {office_type} {election_type} {party}: {len(matches)} races match "
                    f"(election_date {sorted(r.election_date.isoformat() for r in matches)}) — "
                    "add race_election_date to disambiguate"
                )
                continue
            race = matches[0] if matches else None
            if race is None:
                errors.append(f"{abbr} {office_type} {election_type} {party}: no matching race")
                continue

            candidates = {normalize_name(c.name): c for c in db.query(Candidate).filter(Candidate.race_id == race.id).all()}

            existing = (
                db.query(Poll)
                .filter(Poll.race_id == race.id, Poll.pollster == pollster, Poll.field_end_date == date.fromisoformat(field_end_date), Poll.rcv_stage.is_(None) if rcv_stage is None else Poll.rcv_stage == rcv_stage)
                .first()
            )
            if existing:
                db.query(PollResponse).filter(PollResponse.poll_id == existing.id).delete()
                poll = existing
                poll.source_url = source_url
                n_updated += 1
            else:
                poll = Poll(race_id=race.id, pollster=pollster, field_end_date=date.fromisoformat(field_end_date), source_url=source_url, rcv_stage=rcv_stage)
                db.add(poll)
                db.flush()
                n_created += 1

            sample_row = poll_rows[0]
            poll.sample_size = int(sample_row["sample_size"]) if sample_row.get("sample_size") else None
            poll.population = sample_row.get("population") or None
            poll.house_effect_party = sample_row.get("house_effect_party") or None
            poll.house_effect_pts = float(sample_row["house_effect_pts"]) if sample_row.get("house_effect_pts") else None

            for row in poll_rows:
                cand = candidates.get(normalize_name(row["candidate_name"]))
                if cand is None:
                    errors.append(f"{abbr} {office_type} {election_type} {party} / {pollster} {field_end_date}: candidate '{row['candidate_name']}' not found")
                    n_skipped += 1
                    continue
                db.add(PollResponse(poll_id=poll.id, candidate_id=cand.id, pct=float(row["pct"])))

        db.commit()
        print(f"{n_created} polls created, {n_updated} updated, {n_skipped} candidate rows skipped (no match).")
        if errors:
            print(f"{len(errors)} issues:")
            for e in errors:
                print(" ", e)
    finally:
        db.close()


if __name__ == "__main__":
    csv_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CSV
    main(csv_path)
