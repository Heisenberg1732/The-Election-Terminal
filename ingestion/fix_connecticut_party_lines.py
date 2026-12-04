"""One-off repair for Connecticut's 2026 general election: candidates nominated by several parties were stored one party line at a time (so the
Secretary of State winner could read 33,673 votes instead of about 808,000). The parser now adds the lines together
(app/services/connecticut_client.py); this removes the stored single-line rows of the affected candidates and writes the correct figures from the
official feed. Removed rows are saved to output/fix_backups/ first. Safe to run again.

    python -m ingestion.fix_connecticut_party_lines            # show what would change
    python -m ingestion.fix_connecticut_party_lines --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.db import SessionLocal
from app.models.election import ElectionType, Office, Race, RaceStatus, ResultSnapshot
from app.services import connecticut_client
from app.services.live_updater import _write_matched_snapshots
from app.services.results_provider import ConnecticutResultsProvider

SOURCE = "ConnecticutResultsProvider"
BACKUP_DIR = Path(__file__).resolve().parent.parent / "output" / "fix_backups"


async def affected_names(provider: ConnecticutResultsProvider, race: Race) -> set[str]:
    """The candidates this race's official feed lists on more than one party line."""
    election_id = connecticut_client.find_election_id(await provider._elections(), race.party, race.election_date.isoformat())
    if election_id is None:
        return set()
    lookup, state_votes, _towns, _precincts = await provider._election_data(election_id)
    office_id = connecticut_client.match_office(lookup["officeList"], race.office.type, race.office.district)
    if office_id is None:
        return set()
    ids = [key for entry in state_votes.get(office_id) or [] for key in entry]
    lines = Counter(lookup["candidateIds"][key]["NM"] for key in ids if key in lookup["candidateIds"])
    return {name for name, count in lines.items() if count > 1}


def network_winner(db, race: Race) -> int | None:
    """The one candidate the network projections called, whatever the broken official rows said."""
    called = db.query(ResultSnapshot.candidate_id).filter(
        ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None), ResultSnapshot.winner.is_(True),
        ResultSnapshot.source_provider.like("nbc%")).distinct().all()
    return called[0][0] if len(called) == 1 else None


def keep_most_complete_report(db, race: Race, records: list) -> list:
    """Replacement rows carry the most complete reporting figure this source has given for the same place: a later, lower figure would
    otherwise leave the repaired totals ranked below the other candidates' stored rows, and show the count as less complete than it was."""
    best = dict(db.query(ResultSnapshot.county_fips, func.max(ResultSnapshot.pct_reporting)).filter(
        ResultSnapshot.race_id == race.id, ResultSnapshot.source_provider == SOURCE).group_by(ResultSnapshot.county_fips).all())
    return [replace(r, pct_reporting=max(r.pct_reporting, best.get(r.county_fips) or 0.0)) for r in records]


def mark_winner(db, race: Race, winner_id: int) -> None:
    """Carry the call onto the official statewide rows, so the repaired figures show the same winner."""
    rows = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None),
                                           ResultSnapshot.source_provider == SOURCE)
    newest: dict[int, ResultSnapshot] = {}
    for row in rows.order_by(ResultSnapshot.timestamp):
        newest[row.candidate_id] = row
        if row.candidate_id != winner_id and row.winner:
            row.winner = False
    for candidate_id, row in newest.items():
        row.winner = candidate_id == winner_id


async def main(apply: bool) -> None:
    db = SessionLocal()
    provider = ConnecticutResultsProvider(SessionLocal)
    try:
        races = (db.query(Race).join(Office).options(joinedload(Race.office), joinedload(Race.candidates))
                 .filter(Office.state_fips == "09", Race.election_type == ElectionType.GENERAL, Race.election_date == date(2026, 11, 3))
                 .all())
        removed: list[dict] = []
        for race in races:
            names = await affected_names(provider, race)
            candidates = {c.id: c.name for c in race.candidates if c.name in names}
            if not candidates:
                continue
            records = [replace(r, source_provider=SOURCE) for r in await provider.fetch_results(race) or []]
            called = network_winner(db, race) if race.status == RaceStatus.CALLED else None
            correct = {r.candidate_external_id: r.votes for r in records if r.county_fips is None and r.candidate_external_id in names}
            if set(correct) != set(candidates.values()):
                print(f"race {race.id}: the feed does not cover every affected candidate; left alone")
                continue
            rows = db.query(ResultSnapshot).filter(ResultSnapshot.candidate_id.in_(candidates), ResultSnapshot.source_provider == SOURCE).all()
            print(f"race {race.id} {race.office.type.value}: {correct}; {len(rows)} single-line rows to replace")
            if not apply:
                continue
            if list(BACKUP_DIR.glob(f"ct_party_lines_race{race.id}_*.json")):
                print(f"race {race.id}: already repaired")
                continue
            records = keep_most_complete_report(db, race, records)
            removed += [{column.name: getattr(row, column.name) for column in ResultSnapshot.__table__.columns} for row in rows]
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            (BACKUP_DIR / f"ct_party_lines_race{race.id}_{stamp}.json").write_text(
                json.dumps(removed, default=str), encoding="utf-8")
            removed = []
            for row in rows:
                db.delete(row)
            db.flush()
            matched, _final = _write_matched_snapshots(db, race, records, "party-line repair")
            db.flush()
            if called is not None:
                mark_winner(db, race, called)
            db.commit()
            print(f"race {race.id}: replaced; {len(matched)} official records checked")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    asyncio.run(main(parser.parse_args().apply))
