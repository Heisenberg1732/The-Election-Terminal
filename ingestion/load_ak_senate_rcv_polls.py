"""Alaska's U.S. Senate general election polls, split the way Alaska's ballot is: first-past-the-post (every voter's first choice, a four-way field) and ranked-choice (the final round after the lowest
candidates are eliminated and their ballots reallocated).

Until now the Senate race carried one mixed list: some rows were first-choice shares and some were final-round shares (e.g. Data for Progress's Aug 4 poll was stored as 53-47, which is its FINAL round,
and InsiderAdvantage's Oct 10 poll as 50-48, also a final round), and Gerald Heikes (on the ballot since David Leslie's Sept 1 withdrawal) was missing from every poll. This script, idempotent:
  * writes each poll's first-choice shares, Sullivan Jr. and Heikes included, as an ordinary row (rcv_stage NULL) -- the first-past-the-post list;
  * writes the same poll's final-round head-to-head as a FINAL_ROUND row -- the ranked-choice list (the structure the Governor race already uses);
  * adds each poll's intermediate hypothetical rounds (ROUND_1, ROUND_2) where it published them;
  * adds the polls the race lacked (Alaska Survey Research Oct 1-3 and Sep 10-12, Public Policy Polling Oct 14-15).
Numbers are from Wikipedia's "2026 United States Senate election in Alaska" polling tables ("Ranked-choice polls" and "First-past-the-post polls", read 2026-10-29), checked against the pollsters' own
releases where they were reachable (Data for Progress Oct 8-16: first choice 47-44-4-1, final round 51-49; InsiderAdvantage Oct 9-10: final round 50.1-48.0, reported as 50-48). Each figure is a published poll
result, never an estimate of ours. A row not listed here is left as it was.

  python -m ingestion.load_ak_senate_rcv_polls            # apply
  python -m ingestion.load_ak_senate_rcv_polls --dry-run
"""
from __future__ import annotations

import argparse
from datetime import date

from app.db import SessionLocal, init_db
from app.models.election import Candidate, Poll, PollResponse, Race

RACE_ID = 1924
WIKI = "https://en.wikipedia.org/wiki/2026_United_States_Senate_election_in_Alaska#General_election"
PELTOLA, SULLIVAN, JR, HEIKES = "Mary Peltola", "Dan S. Sullivan", "Daniel J. Sullivan Jr.", "Gerald Heikes"

# (pollster as stored, field end, first-choice shares {candidate: pct}, final round {candidate: pct} or None)
FIRST_CHOICE = [
    ("Data for Progress", "2026-10-16", {PELTOLA: .47, SULLIVAN: .44, JR: .04, HEIKES: .01}, {SULLIVAN: .49, PELTOLA: .51}),
    ("Rasmussen Reports", "2026-10-15", {SULLIVAN: .42, PELTOLA: .44, JR: .03, HEIKES: .04}, None),
    ("InsiderAdvantage", "2026-10-10", {SULLIVAN: .43, PELTOLA: .48, JR: .02, HEIKES: .02}, {SULLIVAN: .48, PELTOLA: .50}),
    ("Quantus Insights", "2026-09-30", {SULLIVAN: .46, PELTOLA: .46, JR: .02, HEIKES: .01}, None),
    ("Trafalgar Group", "2026-09-24", {SULLIVAN: .47, PELTOLA: .46, JR: .03, HEIKES: .01}, None),
    ("co/efficient", "2026-09-17", {SULLIVAN: .48, PELTOLA: .46, JR: .01, HEIKES: .01}, None),
    ("Rasmussen Reports", "2026-09-14", {SULLIVAN: .39, PELTOLA: .39, JR: .07, HEIKES: .06}, None),
    ("Fabrizio Ward/ Impact Research", "2026-09-11", {SULLIVAN: .41, PELTOLA: .46, JR: .04, HEIKES: .03}, {SULLIVAN: .47, PELTOLA: .53}),
    ("Data for Progress", "2026-08-04", {SULLIVAN: .41, PELTOLA: .45, JR: .04, HEIKES: .03}, {SULLIVAN: .47, PELTOLA: .53}),
]
# The hypothetical rounds between the first choices and the final round, for the polls that published them (Wikipedia's "Ranked-choice polls" table, rounds 1 and 2 of the instant-runoff count): round 1 counts
# only voters who ranked a candidate; round 2 is after the lowest candidate is eliminated and their ballots reallocated; the last round is the FINAL_ROUND row above. Keyed by (pollster, field end).
ROUNDS = {
    ("Data for Progress", "2026-10-16"): {"ROUND_1": {SULLIVAN: .46, PELTOLA: .49, JR: .04, HEIKES: .01}, "ROUND_2": {SULLIVAN: .46, PELTOLA: .49, JR: .05}},
    ("Alaska Survey Research", "2026-10-03"): {"ROUND_1": {SULLIVAN: .45, PELTOLA: .47, JR: .05, HEIKES: .03}, "ROUND_2": {SULLIVAN: .47, PELTOLA: .48, JR: .05}},
    ("Alaska Survey Research", "2026-09-12"): {"ROUND_1": {SULLIVAN: .44, PELTOLA: .48, JR: .04, HEIKES: .04}, "ROUND_2": {SULLIVAN: .45, PELTOLA: .50, HEIKES: .05}},
    ("Fabrizio Ward/ Impact Research", "2026-09-11"): {"ROUND_1": {SULLIVAN: .43, PELTOLA: .50, JR: .04, HEIKES: .03}, "ROUND_2": {SULLIVAN: .45, PELTOLA: .51, JR: .04}},
    ("Data for Progress", "2026-08-04"): {"ROUND_1": {SULLIVAN: .43, PELTOLA: .49, JR: .05, HEIKES: .03}, "ROUND_2": {SULLIVAN: .45, PELTOLA: .50, JR: .05}},
}

# Polls the race did not have yet: (pollster, field end, sample, population, first-choice, final round, source of the first-choice row, source of the final-round row)
NEW = [
    ("Alaska Survey Research", "2026-10-03", 1512, "LV", {SULLIVAN: .45, PELTOLA: .47, JR: .05, HEIKES: .03}, {SULLIVAN: .49, PELTOLA: .51},
     "https://x.com/The_Real_ASR/status/2107585990869348810", "https://x.com/The_Real_ASR/status/2107851752464884167"),
    ("Alaska Survey Research", "2026-09-12", 1352, "LV", {SULLIVAN: .44, PELTOLA: .48, JR: .04, HEIKES: .04}, {SULLIVAN: .48, PELTOLA: .52}, WIKI, WIKI),
    ("Public Policy Polling", "2026-10-15", 578, "RV", {SULLIVAN: .47, PELTOLA: .48}, None, WIKI, WIKI),
]


def _set_responses(db, poll: Poll, shares: dict, candidates: dict) -> None:
    db.query(PollResponse).filter(PollResponse.poll_id == poll.id).delete()
    for name, pct in shares.items():
        db.add(PollResponse(poll_id=poll.id, candidate_id=candidates[name].id, pct=pct))


def _poll(db, pollster: str, end: str, stage: str | None) -> Poll | None:
    q = db.query(Poll).filter(Poll.race_id == RACE_ID, Poll.pollster == pollster, Poll.field_end_date == date.fromisoformat(end))
    return (q.filter(Poll.rcv_stage.is_(None)) if stage is None else q.filter(Poll.rcv_stage == stage)).first()


def run(db, dry: bool) -> None:
    race = db.get(Race, RACE_ID)
    candidates = {c.name: c for c in db.query(Candidate).filter(Candidate.race_id == RACE_ID)}
    missing = {PELTOLA, SULLIVAN, JR, HEIKES} - set(candidates)
    if race is None or missing:
        raise SystemExit(f"Race {RACE_ID} or candidates missing ({missing}) -- run ingestion.fix_ak_senate_general_candidates first.")
    for pollster, end, first, final in FIRST_CHOICE:
        plain = _poll(db, pollster, end, None)
        if plain is None:
            print(f"  not found, skipped: {pollster} {end}")
            continue
        print(f"  {pollster} {end}: first choice {first}" + (f", final round {final}" if final else ""))
        if dry:
            continue
        _set_responses(db, plain, first, candidates)
        if final:
            row = _poll(db, pollster, end, "FINAL_ROUND")
            if row is None:
                row = Poll(race_id=RACE_ID, pollster=pollster, field_end_date=date.fromisoformat(end), sample_size=plain.sample_size, population=plain.population, source_url=plain.source_url,
                           house_effect_party=plain.house_effect_party, house_effect_pts=plain.house_effect_pts, rcv_stage="FINAL_ROUND")
                db.add(row)
                db.flush()
            _set_responses(db, row, final, candidates)
    for pollster, end, sample, population, first, final, first_url, final_url in NEW:
        print(f"  new: {pollster} {end}: first choice {first}" + (f", final round {final}" if final else ""))
        if dry:
            continue
        plain = _poll(db, pollster, end, None)
        if plain is None:
            plain = Poll(race_id=RACE_ID, pollster=pollster, field_end_date=date.fromisoformat(end), sample_size=sample, population=population, source_url=first_url)
            db.add(plain)
            db.flush()
        _set_responses(db, plain, first, candidates)
        if final:
            row = _poll(db, pollster, end, "FINAL_ROUND")
            if row is None:
                row = Poll(race_id=RACE_ID, pollster=pollster, field_end_date=date.fromisoformat(end), sample_size=sample, population=population, source_url=final_url, rcv_stage="FINAL_ROUND")
                db.add(row)
                db.flush()
            _set_responses(db, row, final, candidates)
    for (pollster, end), rounds in ROUNDS.items():
        base = _poll(db, pollster, end, None)
        if base is None:
            continue
        for stage, shares in rounds.items():
            print(f"  {pollster} {end}: {stage} {shares}")
            if dry:
                continue
            row = _poll(db, pollster, end, stage)
            if row is None:
                source = _poll(db, pollster, end, "FINAL_ROUND") or base
                row = Poll(race_id=RACE_ID, pollster=pollster, field_end_date=date.fromisoformat(end), sample_size=base.sample_size, population=base.population, source_url=source.source_url,
                           house_effect_party=base.house_effect_party, house_effect_pts=base.house_effect_pts, rcv_stage=stage)
                db.add(row)
                db.flush()
            _set_responses(db, row, shares, candidates)
    if not dry:
        db.commit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    init_db()
    session = SessionLocal()
    try:
        run(session, args.dry_run)
    finally:
        session.close()
