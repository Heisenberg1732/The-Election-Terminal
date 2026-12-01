"""Arkansas township results, summed from whole precincts that already carry stored official-export results.

python -m ingestion.arkansas_township_results [--apply]

Arkansas townships are not reporting units: the Secretary of State's results (Tally ENR) are by precinct. A township's result is therefore stored only where the township is exactly the union of
whole precincts -- every precinct that touches it (more than 3% of the precinct's area) lies at least 95% inside it, and those precincts cover at least 95% of the township. (The precinct layer and the
Census township lines are drawn at different dates, so a sliver either way is tolerated; a precinct that is split between townships makes both townships ineligible.) For a race, the township is loaded
only if every one of its precincts has a result for every candidate of that race, so a district race is stored only for townships wholly inside the district. Nothing is allocated by area or
population, no precinct is divided, and no candidate or race is created. Results keep the precinct data's own reporting fraction and its unofficial flag.

Dry-run unless --apply. The loader's own checks apply (one candidate set per race, no duplicates); a rejected row aborts the run.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd

from ingestion import municipal_expansion as expansion
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "election.db"
PRECINCTS = ROOT / "data" / "precinct_geo" / "05_2026.json"
AUDIT = ROOT / "output" / "audits" / "arkansas_townships"
SOURCE_NAME = "Arkansas Secretary of State - Tally ENR, summed by township from whole precincts"
SOURCE_URL = "https://arkansas.tally-enr.com/"
STATE = "05"
TOLERANCE = 0.95            # share of a precinct inside a township (and of a township covered by whole precincts)
MINIMUM_OVERLAP = 0.03      # a precinct touching a township by less than this share of its area is a boundary sliver, not a member


def township_precincts() -> dict[str, list[str]]:
    """{township GEOID (10 digits, as the map's `fips`): [precinct unit ids]} for every township that is exactly the union of whole precincts."""
    from app.geo import load_boundaries as lb

    town = lb.load_county_subdivisions(STATE)
    town = town[(town["ALAND"] > 0) & (town["COUSUBFP"] != "00000")].copy().to_crs(5070)
    town["geometry"] = town.geometry.buffer(0)
    precincts = gpd.read_file(PRECINCTS).to_crs(5070)
    precincts["geometry"] = precincts.geometry.buffer(0)
    pieces = gpd.overlay(precincts[["fips", "geometry"]].rename(columns={"fips": "pid"}), town[["GEOID", "geometry"]], how="intersection", keep_geom_type=True)
    pieces["area"] = pieces.geometry.area
    precinct_area = precincts.set_index("fips").geometry.area
    township_area = town.set_index("GEOID").geometry.area
    pieces["share"] = pieces["area"] / pieces["pid"].map(precinct_area)
    inside = pieces[pieces["share"] >= TOLERANCE]
    covered = inside.groupby("GEOID")["area"].sum() / township_area
    split = pieces[(pieces["share"] < TOLERANCE) & (pieces["share"] > MINIMUM_OVERLAP)].groupby("GEOID").size()
    members = inside.groupby("GEOID")["pid"].apply(sorted)
    return {geoid: members[geoid] for geoid in township_area.index if covered.get(geoid, 0) >= TOLERANCE and split.get(geoid, 0) == 0 and geoid in members.index}


def build() -> tuple[list[dict], dict]:
    mapping = township_precincts()
    index = expansion.MunicipalityIndex(STATE)
    mapping = {g: p for g, p in mapping.items() if g in index.features}          # the map's own townships
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    races = defaultdict(lambda: defaultdict(dict))            # race -> precinct -> candidate -> (votes, pct, reporting, final)
    for race, precinct, candidate, votes, pct, reporting, final in con.execute(
            "select s.race_id, s.precinct_geoid, s.candidate_id, s.votes, s.vote_pct, s.pct_reporting, s.is_final from precinct_snapshots s join races r on r.id = s.race_id "
            "where r.election_date >= '2026-01-01' and r.election_date <= '2026-12-31' and s.votes is not null"):
        races[race][precinct][candidate] = (votes, pct, reporting, final)
    con.close()
    rows, report = [], {"townships_eligible": len(mapping), "races": {}}
    stamp = datetime.now(timezone.utc).isoformat()
    for race, by_precinct in sorted(races.items()):
        expected = set().union(*(set(c) for c in by_precinct.values()))
        loaded = 0
        for geoid, members in sorted(mapping.items()):
            if not all(p in by_precinct and set(by_precinct[p]) == expected for p in members):
                continue
            totals = []
            for p in members:                    # every vote cast for the contest in the precinct (write-ins included): the stored share is votes / that total
                shown = by_precinct[p]
                total = next((v / pct for v, pct, *_ in shown.values() if pct and v), sum(v for v, *_ in shown.values()))
                totals.append(round(total))
            reporting = min(by_precinct[p][c][2] for p in members for c in expected)
            for candidate in sorted(expected):
                rows.append({"race_id": race, "geoid": geoid, "candidate_id": candidate, "votes": sum(by_precinct[p][candidate][0] for p in members),
                             "total_votes": sum(totals), "pct_reporting": reporting if reporting is not None else 1, "is_final": False,
                             "source_name": SOURCE_NAME, "source_url": SOURCE_URL})
            loaded += 1
        report["races"][race] = loaded
    report.update(checked_at=stamp, rows=len(rows), races_with_townships=sum(1 for v in report["races"].values() if v), races_total=len(races),
                  townships_used=len({r["geoid"] for r in rows}))
    return rows, report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    from app.db import SessionLocal

    rows, report = build()
    with SessionLocal() as db:
        expansion.load_verified(db, rows, report, args.apply)
    AUDIT.mkdir(parents=True, exist_ok=True)
    atomic_write_json(AUDIT / ("applied.json" if args.apply else "dry_run.json"), report)
    print(json.dumps({k: v for k, v in report.items() if k != "races"}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
