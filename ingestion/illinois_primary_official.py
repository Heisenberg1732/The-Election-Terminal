"""Illinois' 17 March 2026 primaries from the State Board of Elections' own precinct files (data/municipal_expansion_sources/il_primary, one file per
election authority: 102 counties and six city boards). Election-night pulls had left several races far short (the Democratic governor primary showed
685,035 of about 1.2 million votes). Nothing is deleted: the official figures are added as final rows, which the app then shows. Safe to run again.

    python -m ingestion.illinois_primary_official            # compare only
    python -m ingestion.illinois_primary_official --apply
"""
from __future__ import annotations

import argparse
import csv
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from app.db import SessionLocal
from app.models.election import County, ElectionType, Office, OfficeType, Race, ResultSnapshot
from app.services import race_calling_service

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "data" / "municipal_expansion_sources" / "il_primary"
SOURCE = "Illinois State Board of Elections"
AUTHORITIES = 108
CONTESTS = {"UNITED STATES SENATOR": (OfficeType.SENATE, None), "GOVERNOR AND LIEUTENANT GOVERNOR": (OfficeType.GOVERNOR, None),
            "ATTORNEY GENERAL": (OfficeType.ATTORNEY_GENERAL, None), "SECRETARY OF STATE": (OfficeType.SECRETARY_OF_STATE, None)}
PARTIES = {"DEMOCRATIC": "DEM", "DEMOCRAT": "DEM", "REPUBLICAN": "REP"}
NOT_CANDIDATES = re.compile(r"under votes|over votes|blank ballots|write.?in|no candidate|no valid|^n/?a$|^none$", re.I)
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def letters(name: str) -> str:
    return re.sub(r"[^A-Z]", "", name.upper())


def surname(name: str) -> str:
    words = [w for w in re.sub(r"[^a-z' ]", " ", name.lower()).split() if w not in SUFFIXES]
    return words[-1] if words else ""


def contest_key(name: str) -> tuple[OfficeType, str | None] | None:
    district = re.fullmatch(r"(\d+)(?:ST|ND|RD|TH) CONGRESS", name.strip().upper())
    if district:
        return OfficeType.HOUSE, district.group(1).zfill(2)
    return CONTESTS.get(name.strip().upper())


def read_official(folder: Path = FILES) -> dict:
    """{(office type, district, party): {county name letters: Counter(candidate name)}}"""
    files = sorted(folder.glob("*.csv"))
    if len(files) != AUTHORITIES:
        raise SystemExit(f"expected {AUTHORITIES} election authority files, found {len(files)}")
    results: dict = defaultdict(lambda: defaultdict(Counter))
    for path in files:
        county = letters(path.stem.split("-")[-2])
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.DictReader(handle):
                key = contest_key(row["ContestName"])
                party = PARTIES.get(row["PartyName"].strip().upper().removesuffix(" PARTY"))
                if key is None or party is None or NOT_CANDIDATES.search(row["CandidateName"].strip()):
                    continue
                results[(*key, party)][county][row["CandidateName"].strip()] += int(row["VoteCount"].replace(",", "") or 0)
    return results


def match(race: Race, official: set[str]) -> dict[str, int] | None:
    """Official name -> candidate id, only when every listed candidate is found exactly once."""
    found: dict[str, int] = {}
    for candidate in race.candidates:
        if candidate.withdrawn:
            continue
        names = [n for n in official if surname(n) == surname(candidate.name)]
        if len(names) > 1:
            names = [n for n in names if letters(n)[:3] == letters(candidate.name)[:3]]
        if len(names) != 1 or names[0] in found:
            return None
        found[names[0]] = candidate.id
    return found


def main(apply: bool) -> None:
    official = read_official()
    db = SessionLocal()
    try:
        counties = {letters(c.name): c.fips for c in db.query(County).filter(County.state_fips == "17")}
        races = (db.query(Race).join(Office).filter(Office.state_fips == "17", Race.election_type == ElectionType.PRIMARY,
                                                    Race.election_date >= date(2026, 1, 1), Race.election_date < date(2026, 6, 1)).all())
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        changed = 0
        for race in sorted(races, key=lambda r: (r.office.type.value, r.office.district or "", r.party or "")):
            district = race.office.district if race.office.type == OfficeType.HOUSE else None
            by_county = official.get((race.office.type, district, race.party))
            if not by_county:
                continue
            label = f"race {race.id} {race.office.type.value} {district or ''} {race.party}"
            unknown = set(by_county) - set(counties)
            if unknown:
                raise SystemExit(f"{label}: counties not recognised: {sorted(unknown)}")
            statewide: Counter = sum(by_county.values(), Counter())
            ids = match(race, set(statewide))
            if not ids:
                print(f"{label}: candidates do not match the official list; left alone ({[c.name for c in race.candidates]} / {sorted(statewide)})")
                continue
            left_out = sum(v for n, v in statewide.items() if n not in ids)
            total = sum(statewide.values())
            if not total or left_out > 0.01 * total:
                print(f"{label}: the roster lacks official candidates with {left_out} of {total} votes; left alone")
                continue
            figures = {(None, cid): (statewide[name], statewide[name] / total) for name, cid in ids.items()}
            for county, votes in by_county.items():
                county_total = sum(votes.values())
                for name, cid in ids.items():
                    if county_total:
                        figures[(counties[county], cid)] = (votes[name], votes[name] / county_total)
            latest = race_calling_service.latest_snapshot_map(db, race.id)
            differing = {key: value for key, value in figures.items() if key not in latest or latest[key].votes != value[0]}
            if not differing:
                continue
            before = sum(row.votes or 0 for (county, _c), row in latest.items() if county is None)
            print(f"{label}: statewide {before:,} -> {total - left_out:,}; {len(differing)} figures differ")
            changed += 1
            if not apply:
                continue
            leader = max(ids.values(), key=lambda cid: figures[(None, cid)][0])
            for (county, cid), (votes, share) in figures.items():
                db.add(ResultSnapshot(race_id=race.id, county_fips=county, candidate_id=cid, votes=votes, vote_pct=share, pct_reporting=1.0,
                                      timestamp=now, is_final=True, source_provider=SOURCE,
                                      winner=(cid == leader) if county is None else None))
            db.commit()
        print(f"{changed} races {'updated' if apply else 'would change'}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    main(parser.parse_args().apply)
