"""One-off repair of the 2026 primaries in Connecticut, Vermont and Maine: towns that share a county's name (Hartford, Chittenden, York ...) held the
whole county's totals.

- Connecticut: the correct town rows were loaded later but rank below the first, county-total rows. Those are removed.
- Vermont: the county rows had replaced civicapi.org's own township rows. They are removed and the township figures loaded.
- Maine: civicapi.org itself folds the county into the township of the same name, and the Secretary of State's site refuses automated downloads, so
  the impossible rows are removed and those towns show no primary figures until a correct source is loaded.

Removed rows are saved to output/fix_backups/ first. Safe to run again.

    python -m ingestion.fix_county_named_towns            # show what would change
    python -m ingestion.fix_county_named_towns --apply
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from app.db import SessionLocal
from app.models.election import County, ElectionType, Office, OfficeType, Race, ResultSnapshot
from app.services import race_calling_service
from ingestion import load_civicapi

BACKUP_DIR = Path(__file__).resolve().parent.parent / "output" / "fix_backups"

COUNTY_NAMES = {
    "09": {"Fairfield", "Hartford", "Litchfield", "Middlesex", "New Haven", "New London", "Tolland", "Windham"},
    "23": {"Androscoggin", "Aroostook", "Cumberland", "Franklin", "Hancock", "Kennebec", "Knox", "Lincoln", "Oxford", "Penobscot", "Piscataquis",
           "Sagadahoc", "Somerset", "Waldo", "Washington", "York"},
    "50": {"Addison", "Bennington", "Caledonia", "Chittenden", "Franklin", "Grand Isle", "Lamoille", "Orange", "Orleans", "Rutland", "Washington",
           "Windham", "Windsor"},
}

# civicapi.org's Vermont primaries of 11 August 2026.
VERMONT_RACES = {
    (OfficeType.HOUSE, "DEM"): 86297, (OfficeType.HOUSE, "REP"): 86076,
    (OfficeType.GOVERNOR, "DEM"): 86049, (OfficeType.GOVERNOR, "REP"): 86121,
    (OfficeType.LIEUTENANT_GOVERNOR, "DEM"): 86050, (OfficeType.LIEUTENANT_GOVERNOR, "REP"): 86122,
    (OfficeType.ATTORNEY_GENERAL, "DEM"): 86119, (OfficeType.ATTORNEY_GENERAL, "REP"): 86120,
    (OfficeType.SECRETARY_OF_STATE, "DEM"): 86123, (OfficeType.SECRETARY_OF_STATE, "REP"): 86125,
}


def primaries(db, state: str) -> list[Race]:
    return (db.query(Race).join(Office).filter(Office.state_fips == state, Race.election_type == ElectionType.PRIMARY,
                                               Race.election_date >= date(2026, 1, 1), Race.election_date < date(2027, 1, 1)).all())


def named_towns(db, state: str) -> dict[str, str]:
    return {c.fips: c.name for c in db.query(County).filter(County.state_fips == state) if c.name.split(" (")[0] in COUNTY_NAMES[state]}


def town_rows(db, race: Race, fips: str) -> list[ResultSnapshot]:
    return db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips == fips,
                                           ResultSnapshot.round_number.is_(None)).all()


def connecticut(db) -> list[ResultSnapshot]:
    """The final-marked county totals of primary night, where a later load gave the same candidate in the same town far fewer votes."""
    bad = []
    towns = named_towns(db, "09")
    for race in primaries(db, "09"):
        for fips in towns:
            by_candidate = defaultdict(list)
            for row in town_rows(db, race, fips):
                by_candidate[row.candidate_id].append(row)
            for rows in by_candidate.values():
                first = [r for r in rows if r.is_final and r.source_provider is None and r.votes]
                for row in first:
                    later = [r.votes for r in rows if r.timestamp > row.timestamp and r.votes is not None]
                    if later and max(later) * 1.5 < row.votes:
                        bad.append(row)
    return bad


def vermont(db) -> tuple[list[ResultSnapshot], list[ResultSnapshot]]:
    bad, good = [], []
    towns = named_towns(db, "50")
    for race in primaries(db, "50"):
        source = VERMONT_RACES.get((race.office.type, race.party))
        if source is None:
            continue
        detail = load_civicapi.race_detail(source)
        townships = {r["name"].lower().removesuffix(" township"): r for r in (detail.get("region_results") or {}).values()
                     if r.get("type") == "Town" and r["name"].lower().endswith(" township")}
        by_surname = {c.name.split()[-1].lower(): c for c in race.candidates}
        stamp = datetime.fromisoformat(detail["last_updated"].replace("Z", "+00:00")).replace(tzinfo=None)
        for fips, name in towns.items():
            region = townships.get(name.split(" (")[0].lower())
            if region is None:
                continue
            figures = {by_surname[key].id: c for c in region.get("candidates", [])
                       if (key := c["name"].split()[-1].lower()) in by_surname}
            rows = town_rows(db, race, fips)
            shown = {c: s.votes for (f, c), s in race_calling_service.latest_snapshot_map(db, race.id).items() if f == fips}
            if not figures or all(shown.get(candidate) == c.get("votes") for candidate, c in figures.items()):
                continue
            # Only a town showing several times the township's own count holds county totals.
            if sum(v or 0 for v in shown.values()) <= 3 * sum(c.get("votes") or 0 for c in figures.values()):
                continue
            bad += rows
            for candidate, c in figures.items():
                percent = c.get("percent")
                good.append(ResultSnapshot(race_id=race.id, county_fips=fips, candidate_id=candidate, votes=c.get("votes"),
                                           vote_pct=None if percent is None else percent / 100.0,
                                           pct_reporting=(region.get("percent_reporting") or 0) / 100.0, timestamp=stamp,
                                           is_final=(region.get("percent_reporting") or 0) >= 99.5))
    return bad, good


def maine(db) -> list[ResultSnapshot]:
    """A town cannot cast more primary votes than it cast in November (or, with no November figure, five times its other June primary)."""
    bad = []
    towns = named_towns(db, "23")
    november: dict[str, int] = defaultdict(int)
    senate: dict[str, int] = defaultdict(int)
    general = (db.query(Race).join(Office).filter(Office.state_fips == "23", Office.type == OfficeType.SENATE,
                                                  Race.election_type == ElectionType.GENERAL, Race.election_date == date(2026, 11, 3)).one())
    for (fips, _candidate), row in race_calling_service.latest_snapshot_map(db, general.id).items():
        november[fips] += row.votes or 0
    maps = {race.id: (race, race_calling_service.latest_snapshot_map(db, race.id)) for race in primaries(db, "23")}
    for race, latest in maps.values():
        if race.office.type == OfficeType.SENATE and race.party == "DEM":
            for (fips, _candidate), row in latest.items():
                senate[fips] += row.votes or 0
    for race, latest in maps.values():
        for fips in towns:
            total = sum(row.votes or 0 for (f, _c), row in latest.items() if f == fips)
            ceiling = november[fips] or 5 * senate[fips]
            if ceiling and total > ceiling:
                bad += town_rows(db, race, fips)
    return bad


def main(apply: bool) -> None:
    db = SessionLocal()
    try:
        vt_bad, vt_good = vermont(db)
        found = {"Connecticut": connecticut(db), "Vermont": vt_bad, "Maine": maine(db)}
        for state, rows in found.items():
            places = {(r.race_id, r.county_fips) for r in rows}
            print(f"{state}: {len(rows)} rows to remove in {len(places)} town results")
        print(f"Vermont: {len(vt_good)} township rows to load")
        rows = [r for group in found.values() for r in group]
        if not apply or not rows:
            return
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        columns = ResultSnapshot.__table__.columns
        (BACKUP_DIR / f"county_named_towns_{datetime.now():%Y%m%d_%H%M%S}.json").write_text(
            json.dumps([{c.name: getattr(r, c.name) for c in columns} for r in rows], default=str), encoding="utf-8")
        for row in rows:
            db.delete(row)
        db.add_all(vt_good)
        db.commit()
        print("applied")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    main(parser.parse_args().apply)
