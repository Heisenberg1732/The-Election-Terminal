"""Washington's 4 August 2026 U.S. House primaries from the Secretary of State's own results service. Election-night pulls had left the district totals
short (and the 6th District's county figures wrong). The official figures are added as final rows, keeping the winners and advancing candidates
already marked; county rows for counties the official breakdown does not list in a district are removed (saved to output/fix_backups/ first).
Safe to run again.

    python -m ingestion.washington_primary_official            # compare only
    python -m ingestion.washington_primary_official --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from app.db import SessionLocal
from app.models.election import County, ElectionType, Office, OfficeType, Race, ResultSnapshot
from app.services import enhanced_voting_client as voting
from app.services import race_calling_service
from ingestion import merge_duplicate_candidates as merging
from ingestion.illinois_primary_official import letters, match, surname

BASE = "https://results.votewa.gov/results/public/api/elections/washington"
ELECTION = "20260804"
SOURCE = "Washington Secretary of State"
BACKUP_DIR = Path(__file__).resolve().parent.parent / "output" / "fix_backups"


async def breakdown(client: httpx.AsyncClient, item: str) -> dict | None:
    """The service now and then answers 404 for a contest it lists, so ask a few times before giving up."""
    for attempt in range(4):
        try:
            return await voting.fetch_ballot_item_detail(client, BASE, ELECTION, item)
        except httpx.HTTPError:
            await asyncio.sleep(2 * (attempt + 1))
    return None


async def official(races: list[Race]) -> dict[int, tuple[dict, dict]]:
    """{race id: ({candidate name: votes}, {county name letters: {candidate name: votes}})}"""
    found = {}
    async with httpx.AsyncClient(timeout=60) as client:
        items = await voting.fetch_ballot_items(client, BASE, ELECTION)
        for race in races:
            contest = voting.match_contest(items, race.office.type, race.office.district)
            if contest is None:
                print(f"race {race.id}: no official contest; left alone")
                continue
            status = contest.get("reportingStatus") or {}
            if (status.get("reportingUnits") or 0) < (status.get("totalUnits") or 0):
                # Seen for the 6th District: Clallam County reads as not reported, so the service's own total leaves its votes out.
                print(f"race {race.id}: the state service is missing a county for this district; left alone")
                continue
            statewide = {r.name: r.votes for r in voting.contest_to_results(contest)}
            detail = await breakdown(client, contest.get("id") or contest.get("ballotItemId"))
            if detail is None:
                print(f"race {race.id}: the state service did not return the county breakdown; left alone (run again later)")
                continue
            counties = {letters(place.locality_name.removesuffix(" County").removesuffix(" COUNTY")):
                        {r.name: r.votes for r in place.choices} for place in voting.breakdown_to_localities(detail)}
            found[race.id] = (statewide, counties)
    return found


def fold_duplicates(db, race: Race, official_names: list[str], apply: bool) -> None:
    """The 4th and 5th Districts listed a few people twice ("John Hughs" / "John C. Hughs"): keep the row that holds the county results."""
    for name in official_names:
        same = [c for c in race.candidates if letters(surname(c.name))[:4] == letters(surname(name))[:4] and letters(c.name)[:1] == letters(name)[:1]]
        if len(same) < 2:
            continue
        rows = {c.id: db.query(ResultSnapshot).filter(ResultSnapshot.candidate_id == c.id, ResultSnapshot.county_fips.isnot(None)).count()
                for c in same}
        keep, *others = sorted(same, key=lambda c: (-rows[c.id], c.id))
        print(f"race {race.id}: {name}: keep row {keep.id}, fold in {[c.id for c in others]}")
        if not apply:
            continue
        party = keep.party
        keep_id, other_ids = keep.id, [c.id for c in others]
        db.commit()
        con = sqlite3.connect(merging.DB, timeout=120, isolation_level=None)
        con.executemany("update candidates set party=? where id=?", [(party, i) for i in (keep_id, *other_ids)])
        for other in other_ids:
            summary = merging.plan(con, keep_id, other)
            merging.REPORTS.mkdir(parents=True, exist_ok=True)
            (merging.REPORTS / f"merge_{keep_id}_{other}.json").write_text(json.dumps(summary, default=str), encoding="utf-8")
            merging.apply(con, keep_id, other, name, None, summary)
        con.close()
        db.expire_all()


def main(apply: bool) -> None:
    db = SessionLocal()
    try:
        races = (db.query(Race).join(Office).filter(Office.state_fips == "53", Office.type == OfficeType.HOUSE,
                                                    Race.election_type == ElectionType.PRIMARY, Race.election_date == date(2026, 8, 4)).all())
        known = {letters(c.name): c.fips for c in db.query(County).filter(County.state_fips == "53")}
        figures_by_race = asyncio.run(official(races))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for race in sorted(races, key=lambda r: r.office.district or ""):
            if race.id not in figures_by_race:
                continue
            statewide, counties = figures_by_race[race.id]
            label = f"race {race.id} CD {race.office.district}"
            fold_duplicates(db, race, [n for n in statewide if not n.lower().startswith("write")], apply)
            ids = match(race, set(statewide))
            total = sum(statewide.values())
            if not ids or not total or sum(v for n, v in statewide.items() if n not in ids) > 0.01 * total:
                print(f"{label}: candidates do not match the official list; left alone")
                continue
            if set(counties) - set(known):
                print(f"{label}: counties not recognised: {sorted(set(counties) - set(known))}; left alone")
                continue
            figures = {(None, cid): (statewide[name], statewide[name] / total) for name, cid in ids.items()}
            for county, votes in counties.items():
                county_total = sum(votes.values())
                for name, cid in ids.items():
                    if county_total:
                        figures[(known[county], cid)] = (votes.get(name, 0), votes.get(name, 0) / county_total)
            latest = race_calling_service.latest_snapshot_map(db, race.id)
            differing = [key for key, value in figures.items() if key not in latest or latest[key].votes != value[0]]
            listed = {known[county] for county in counties}
            stray = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.isnot(None),
                                                    ResultSnapshot.county_fips.notin_(listed)).all()
            if not differing and not stray:
                continue
            before = sum(row.votes or 0 for (county, _c), row in latest.items() if county is None)
            print(f"{label}: district {before:,} -> {total:,}; {len(differing)} figures differ; {len(stray)} rows in counties outside the district")
            if not apply:
                continue
            if stray:
                BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                columns = ResultSnapshot.__table__.columns
                (BACKUP_DIR / f"wa_primary_race{race.id}_{datetime.now():%Y%m%d_%H%M%S}.json").write_text(
                    json.dumps([{c.name: getattr(r, c.name) for c in columns} for r in stray], default=str), encoding="utf-8")
                for row in stray:
                    db.delete(row)
            for (county, cid), (votes, share) in figures.items():
                prior = latest.get((county, cid))
                db.add(ResultSnapshot(race_id=race.id, county_fips=county, candidate_id=cid, votes=votes, vote_pct=share, pct_reporting=1.0,
                                      timestamp=now, is_final=True, source_provider=SOURCE,
                                      winner=None if prior is None else prior.winner, advanced=None if prior is None else prior.advanced))
            db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    main(parser.parse_args().apply)
