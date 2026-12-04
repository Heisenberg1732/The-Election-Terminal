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

from app.models.election import County, Office, OfficeType, Race, ResultSnapshot
from app.services import race_calling_service
from ingestion import iowa_clarity
from ingestion.clarity_municipal import is_write_in, norm, surname

LOG = iowa_clarity.ROOT / "data" / "iowa_primary_corrections.json"
PROVIDER = "IowaSecretaryOfState"
STATEWIDE = {"United States Senator": OfficeType.SENATE, "Governor and Lt. Governor": OfficeType.GOVERNOR, "Governor": OfficeType.GOVERNOR, "Secretary of State": OfficeType.SECRETARY_OF_STATE,
             "Attorney General": OfficeType.ATTORNEY_GENERAL}
DISTRICTED = {"United States Representative": (OfficeType.HOUSE, 2), "State Senator": (OfficeType.STATE_LEG_UPPER, 3), "State Representative": (OfficeType.STATE_LEG_LOWER, 3)}
TITLED = {"Auditor of State": "Iowa State Auditor", "Treasurer of State": "Iowa State Treasurer", "Secretary of Agriculture": "Iowa Secretary of Agriculture"}


def parse_title(title: str) -> tuple[OfficeType, str | None, str | None] | None:
    """(office type, district or office title, primary party) of a Secretary of State contest title, or None for an office the app does not carry."""
    party = None
    suffix = re.search(r"\s+-\s+(Rep|Dem)\.$", title)
    if suffix:
        party, title = suffix.group(1).upper(), title[:suffix.start()]
    if title in STATEWIDE:
        return STATEWIDE[title], None, party
    district = re.fullmatch(r"(United States Representative|State Senator|State Representative) District (\d+)", title)
    if district:
        office, width = DISTRICTED[district.group(1)]
        return office, district.group(2).zfill(width), party
    if title in TITLED:
        return OfficeType.OTHER_STATEWIDE, TITLED[title], party
    judge = re.fullmatch(r"Court of Appeals Judge - (.+)", title)
    if judge:
        return OfficeType.OTHER_STATEWIDE, f"Iowa Court of Appeals - {judge.group(1)} Retention", party
    amendment = re.fullmatch(r"Constitutional (Amendment \d+)", title)
    if amendment:
        return OfficeType.BALLOT_MEASURE, amendment.group(1), party
    return None


def race_for(races: list[Race], title: str, kind: str) -> Race | None:
    parsed = parse_title(title)
    if parsed is None:
        return None
    office, detail, party = parsed
    if (party is not None) != (kind == "PRIMARY"):
        return None
    found = []
    for race in races:
        if race.office.type != office or race.election_type.value != kind:
            continue
        if office == OfficeType.OTHER_STATEWIDE:
            if race.office.title != detail:
                continue
        elif detail is not None and race.office.district != detail:
            continue
        if party and (race.party or "").upper()[:3] != party:
            continue
        found.append(race)
    if len(found) > 1:
        raise ValueError(f"{title!r}: {len(found)} races fit")
    return found[0] if found else None


def candidates_for(race: Race, choices: list[str], rank) -> dict[int, object]:
    """choice index -> candidate. Among duplicate rows for one person, `rank` picks the one the county results use."""
    active = [c for c in race.candidates if not c.withdrawn or race.election_type.value == "PRIMARY"]
    mapping: dict[int, object] = {}
    for index, choice in enumerate(choices):
        if race.office.type == OfficeType.GOVERNOR:
            choice = re.split(r"\s+and\s+", choice)[0]                                       # "Governor and Lt. Governor" tickets are named for the candidate for governor
        if is_write_in(choice):
            hits = [c for c in active if is_write_in(c.name)]
        elif norm(choice) in {"yes", "no"}:
            hits = [c for c in active if norm(c.name) == norm(choice)]
        else:
            hits = [c for c in active if not is_write_in(c.name) and surname(c.name) == surname(choice)]
            if len({norm(c.name).split()[0] for c in hits}) > 1:                       # two people of one surname: the first name decides
                hits = [c for c in hits if norm(c.name).split()[0] == norm(choice).split()[0]]
        if hits:
            mapping[index] = max(hits, key=rank)
    if len({c.id for c in mapping.values()}) != len(mapping):
        raise ValueError(f"race {race.id}: two choices match one candidate ({choices})")
    return mapping


def _slug(name: str) -> str:
    return re.sub("[^a-z]", "", name.lower())


def official_figures(races: list[Race], data: dict[str, dict], counties: dict[str, str], rank) -> dict[int, dict[str | None, tuple[dict[int, int], int]]]:
    """race id -> geography (county FIPS, or None for the whole race) -> (candidate id -> votes, all votes cast in the contest, write-ins included)."""
    figures: dict = {}
    for county, payload in data.items():
        fips = counties[_slug(county)]
        for contest in iowa_clarity.contests(payload):
            race = race_for(races, contest["title"], "PRIMARY")
            if race is None:
                continue
            mapping = candidates_for(race, contest["choices"], rank)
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
