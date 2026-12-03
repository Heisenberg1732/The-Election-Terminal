"""Corrects the stored Iowa 2026 primary figures (county rows and statewide / district totals) to the Secretary of State's precinct results (ingestion/iowa_clarity.py).

Several came from earlier election-night pulls (the Republican U.S. Senate statewide total was a partial count shown as complete). Only figures that already exist are corrected, in place, on the row the
site shows; nothing is added. A race's totals are left alone, and reported, if the official figures would move the lead away from its marked winner (a winner mark on a county row names the race's
winner, not the county's leader, and is kept).

    python -m ingestion.iowa_primary_official            # list what differs
    python -m ingestion.iowa_primary_official --apply    # correct it (safe to re-run; run it on the server too)
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from datetime import date

from sqlalchemy.orm import joinedload

from app.models.election import County, Office, Race, ResultSnapshot
from app.services import race_calling_service
from ingestion import iowa_clarity
from ingestion import iowa_municipal as iowa

LOG = iowa_clarity.ROOT / "data" / "iowa_primary_corrections.json"
PROVIDER = "IowaSecretaryOfState"


def _slug(name: str) -> str:
    return re.sub("[^a-z]", "", name.lower())


def official_figures(races: list[Race], data: dict[str, dict], counties: dict[str, str], rank) -> dict[int, dict[str | None, tuple[dict[int, int], int]]]:
    """race id -> geography (county FIPS, or None for the whole race) -> (candidate id -> votes, all votes cast in the contest, write-ins included)."""
    figures: dict = {}
    for county, payload in data.items():
        fips = counties[_slug(county)]
        for contest in iowa_clarity.contests(payload):
            race = iowa.race_for(races, contest["title"], "PRIMARY")
            if race is None:
                continue
            mapping = iowa.candidates_for(race, contest["choices"], rank)
            votes = {candidate.id: contest["totals"][index] for index, candidate in mapping.items()}
            total = sum(contest["totals"])
            by_place = figures.setdefault(race.id, {})
            by_place[fips] = (votes, total)
            whole, cast = by_place.get(None, ({}, 0))
            by_place[None] = ({c: whole.get(c, 0) + votes.get(c, 0) for c in set(whole) | set(votes)}, cast + total)
    return figures


def corrections(rows: dict[int, ResultSnapshot], votes: dict[int, int], total: int, whole_race: bool) -> list[tuple[ResultSnapshot, int, float]] | None:
    """The (row, official votes, official share) changes for one geography: empty when every stored figure already matches, None when a race's totals would move the lead away from its marked winner."""
    shared = [(row, votes[candidate]) for candidate, row in rows.items() if candidate in votes]
    if not total or all(row.votes == official for row, official in shared):
        return []
    leader = max(votes, key=votes.get)
    if whole_race and any(row.winner and row.candidate_id != leader and not row.advanced for row, _ in shared):
        return None
    return [(row, official, round(official / total, 4)) for row, official in shared]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the corrections (otherwise only list them)")
    args = parser.parse_args(argv)
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        races = (db.query(Race).options(joinedload(Race.candidates), joinedload(Race.office)).join(Office)
                 .filter(Office.state_fips == "19", Race.election_date >= date(2026, 1, 1), Race.election_date < date(2027, 1, 1)).all())
        counties = {_slug(c.name): c.fips for c in db.query(County).filter(County.state_fips == "19")}
        names = {fips: name for name, fips in counties.items()}
        shown = {r.id: race_calling_service.latest_snapshot_map(db, r.id) for r in races if r.election_type.value == "PRIMARY"}

        def rank(candidate):
            rows = [key for key in shown.get(candidate.race_id, {}) if key[1] == candidate.id]
            return (len(rows), -candidate.id)

        figures = official_figures(races, iowa_clarity.load("PRIMARY"), counties, rank)
        log, held, tally = [], [], collections.Counter()
        for race_id, places in sorted(figures.items()):
            for place, (votes, total) in sorted(places.items(), key=lambda item: item[0] or ""):
                rows = {candidate: row for (fips, candidate), row in shown[race_id].items() if fips == place}
                changes = corrections(rows, votes, total, place is None)
                if changes is None:
                    held.append(f"race {race_id} {names.get(place, 'whole race')}")
                    continue
                if not changes:
                    continue
                tally["whole-race totals" if place is None else "county contests"] += 1
                for row, official, share in changes:
                    log.append({"snapshot": row.id, "race": race_id, "county": place, "candidate": row.candidate.name, "votes": [row.votes, official], "vote_pct": [row.vote_pct, share],
                                "pct_reporting": [row.pct_reporting, 1.0], "is_final": [row.is_final, True], "source_provider": [row.source_provider, PROVIDER]})
                    if args.apply:
                        row.votes, row.vote_pct, row.pct_reporting, row.is_final, row.source_provider = official, share, 1.0, True, PROVIDER
        if args.apply and log:
            db.commit()
            LOG.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{'corrected' if args.apply else 'would correct'}: {tally['whole-race totals']} whole-race totals, {tally['county contests']} county contests, {len(log)} figures")
        for line in held:
            print("left alone (would change a marked winner):", line)
        for item in log:
            if item["county"] is None:
                print(f"  race {item['race']} {item['candidate']}: {item['votes'][0]} -> {item['votes'][1]}")
        per_county = collections.Counter(names[i["county"]] for i in log if i["county"] and i["votes"][0] != i["votes"][1])
        print(f"  counties with changed figures: {len(per_county)}; most: {per_county.most_common(6)}")
        gaps = collections.Counter()
        for item in log:
            if item["county"] and item["votes"][0] is not None:
                gap = abs(item["votes"][0] - item["votes"][1])
                gaps["unchanged" if not gap else "small (within 1% or 5 votes)" if gap <= max(5, 0.01 * item["votes"][1]) else "larger"] += 1
        print("  county figures:", dict(gaps))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
