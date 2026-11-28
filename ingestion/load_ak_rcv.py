"""Load Alaska's published ranked-choice tabulation into the November general race.

Run: python -m ingestion.load_ak_rcv [--office HOUSE|SENATE] [--file PATH]
With no --file it fetches the Division of Elections' own RCV Detailed Report (see app/services/alaska_rcv_client.py); while that is not posted yet it says so and changes nothing.

What it writes, only from the report: one statewide ResultSnapshot per candidate per round (round_number set), Race.is_rcv = True, and -- once the final round has a candidate over half of
the continuing votes -- the race is called for that candidate on the Division's own tabulation (is_final only for the Division's *Official* report; its unofficial one is a completed
tabulation but not yet certified). Round 1 replaces the earlier first-choice statewide rows, as the Maine loader does. County / State House district rows are first-choice only and untouched.
A report candidate that cannot be matched to exactly one candidate already on the race stops the load: a name is never guessed or created.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.db import SessionLocal, init_db
from app.models.election import (
    CallBasis, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State,
)
from app.services import alaska_rcv_client as client
from app.services.results_provider import REPORTING_BASIS_UNKNOWN

logger = logging.getLogger(__name__)
GENERAL_DATE = date(2026, 11, 3)
SOURCE = "Alaska Division of Elections RCV Detailed Report"


class UnmatchedCandidate(ValueError):
    pass


def find_race(db: Session, office: str) -> Race | None:
    return (
        db.query(Race).join(Office, Race.office_id == Office.id).join(State, Office.state_fips == State.fips)
        .filter(State.abbr == "AK", Office.type == OfficeType(office), Race.election_type == ElectionType.GENERAL,
                Race.election_date == GENERAL_DATE, Race.is_runoff.is_(False))
        .first()
    )


def _roster(db: Session, race: Race) -> list[Candidate]:
    """The race's candidates, skipping the write-in bucket and any duplicate spelling that never received a vote row."""
    voted = {cid for (cid,) in db.query(ResultSnapshot.candidate_id).filter(ResultSnapshot.race_id == race.id).distinct()}
    candidates = db.query(Candidate).filter(Candidate.race_id == race.id).all()
    return [c for c in candidates if c.id in voted and "write-in" not in c.name.lower()] or candidates


def load_report(db: Session, race: Race, report: client.RcvReport, now: datetime | None = None) -> dict:
    """Write one parsed report onto the race. Returns a small summary; raises UnmatchedCandidate before changing anything if a name cannot be matched."""
    if not report.rounds:
        raise ValueError("report has no rounds")
    roster = _roster(db, race)
    matched: dict[str, Candidate] = {}
    for lines in report.rounds.values():
        for line in lines:
            if line.name in matched:
                continue
            candidate = client.match_candidate(line.name, roster)
            if candidate is None:
                raise UnmatchedCandidate(f"{line.name!r} does not match exactly one candidate on race {race.id}")
            matched[line.name] = candidate

    now = now or datetime.now(timezone.utc)
    winner_line = report.winner()
    winner_id = matched[winner_line.name].id if winner_line else None
    final_round = report.final_round
    complete = winner_line is not None

    db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None)).delete()
    written = 0
    for round_number, lines in sorted(report.rounds.items()):
        total = sum(line.votes for line in lines)
        for line in lines:
            candidate = matched[line.name]
            is_last = round_number == final_round
            db.add(ResultSnapshot(
                race_id=race.id, county_fips=None, candidate_id=candidate.id, votes=line.votes,
                vote_pct=line.votes / total if total else None, pct_reporting=1.0, timestamp=now,
                is_final=bool(report.official and is_last and complete),
                winner=(candidate.id == winner_id) if is_last and complete else None,
                round_number=round_number, reporting_basis=REPORTING_BASIS_UNKNOWN,
                source_published_at=report.generated_at.replace(tzinfo=timezone.utc) if report.generated_at else None,
                source_provider=SOURCE,
            ))
            written += 1
    race.is_rcv = True
    if complete:
        race.status = RaceStatus.CALLED
        race.call_basis = CallBasis.PROVIDER_FINAL
        race.called_at = race.called_at or now.replace(tzinfo=None)
    db.commit()
    return {"race_id": race.id, "rounds": len(report.rounds), "snapshots": written, "winner": winner_line.name if winner_line else None, "official": report.official}


async def sync(office: str = "HOUSE", session_factory=SessionLocal, report: client.RcvReport | None = None) -> dict | None:
    """Fetch (unless a report is given) and load. None when the Division has not published the report yet or the race is not in the database."""
    if report is None:
        report = await client.fetch_report(office)
    if report is None:
        return None
    db = session_factory()
    try:
        race = find_race(db, office)
        if race is None:
            return None
        return load_report(db, race, report)
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--office", choices=sorted(client.REPORT_STEMS), default="HOUSE")
    parser.add_argument("--file", type=Path, help="a saved copy of the report instead of fetching it")
    args = parser.parse_args()
    init_db()
    report = client.parse_report(client.decode_report(args.file.read_bytes())) if args.file else None
    result = asyncio.run(sync(args.office, report=report))
    print(result if result else f"Alaska has not published its {args.office} RCV Detailed Report yet (or the race is missing); nothing changed.")


if __name__ == "__main__":
    main()
