"""Bind official IN/TX/MD legislative returns and optionally import snapshots.

Run against a backup first. Identities match exact normalized full names and
party, or an explicit alternate full name published in the same official row.
Unmatched, unambiguous official nominees are added; existing rows are retained.
No geographic allocations, inferred votes, certification or calls are made.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, selectinload

from app.models.election import Candidate, County, ElectionType, Office, Race, RaceStatus, STATE_LEGISLATIVE_OFFICE_TYPES
from app.services import official_legislative as official
from app.services.us_general_results import name_key


def load_sources(folder):
    read = lambda name: json.loads((folder / name).read_text(encoding="utf-8-sig"))
    return {
        "IN": official.parse_indiana(read("in_settings.json"), {"STATE_LEG_UPPER": read("in_OffCatC_1018_A.json"), "STATE_LEG_LOWER": read("in_OffCatC_1040_A.json")}),
        "TX": official.parse_texas((folder / "txsos.html").read_text(encoding="utf-8-sig")),
        **(
            {
                "MD": official.parse_maryland(
                    [(folder / f"md_{tag}.html").read_text(encoding="utf-8") for tag in ("senate", "house")],
                    {unit: (b["name"], (folder / f"md_county_{unit}.html").read_text(encoding="utf-8")) for unit, b in read("md_county_sources.json").items()},
                )
            }
            if (folder / "md_county_sources.json").exists()
            else {}
        ),
    }


def bind_and_import(db, sources, *, ingest=False, aliases=None):
    aliases = aliases or {}
    bindings = {}
    report = {"bound": {}, "positive": {}, "added_candidates": [], "rejected": [], "snapshots_matched": 0}
    races = (
        db.query(Race)
        .join(Office)
        .filter(
            Race.election_type == ElectionType.GENERAL,
            Race.election_date == date.fromisoformat(official.DAY),
            Office.type.in_(tuple(STATE_LEGISLATIVE_OFFICE_TYPES)),
            Office.state_fips.in_(("18", "48", "24")),
        )
        .options(selectinload(Race.candidates), selectinload(Race.office))
        .all()
    )
    lookup = {(r.office.state_fips, r.office.type.value, official.district_key(r.office.district)): r for r in races}
    known_units = {c.fips for c in db.query(County).filter(County.state_fips.in_(("18", "48", "24")))}
    when = datetime.now(timezone.utc)
    for state, contests in sources.items():
        fips = {"IN": "18", "TX": "48", "MD": "24"}[state]
        report["bound"][state] = 0
        report["positive"][state] = 0
        for key, contest in contests.items():
            race = lookup.get((fips, contest["office_type"], contest["district"]))
            if race is None:
                report["rejected"].append({"state": state, "contest": key, "reason": "missing exact district/race"})
                continue
            try:
                with db.begin_nested():
                    choices = {}
                    used = set()
                    added = []
                    for source in contest["choices"]:
                        names = {name_key(n) for n in [source["name"], *source.get("aliases", [])]}
                        exact = [c for c in race.candidates if not c.withdrawn and official.party(c.party) == source["party"] and name_key(c.name) == name_key(source["name"])]
                        candidates = exact or [c for c in race.candidates if not c.withdrawn and official.party(c.party) == source["party"] and name_key(c.name) in names]
                        reviewed = aliases.get(f"{state}:{key}:{source['name']}")
                        if reviewed:
                            if reviewed["source_party"] != source["party"]:
                                raise ValueError("reviewed source party changed")
                            candidates = [c for c in race.candidates if not c.withdrawn and c.name == reviewed["db_name"] and c.party == reviewed["db_party"]]
                            if len(candidates) != 1:
                                raise ValueError("reviewed database candidate changed")
                        if len(candidates) > 1:
                            raise ValueError("ambiguous exact candidate name")
                        if candidates:
                            candidate = candidates[0]
                        else:
                            # Full official ballot name, never a guessed nickname.
                            candidate = Candidate(race_id=race.id, name=source["name"], party=source["party"])
                            db.add(candidate)
                            db.flush()
                            race.candidates.append(candidate)
                            added.append({"race_id": race.id, "candidate_id": candidate.id, "name": candidate.name, "party": candidate.party})
                        if candidate.id in used:
                            raise ValueError("two source choices match one candidate")
                        used.add(candidate.id)
                        choices[source["key"]] = {"candidate_id": candidate.id, "db_name": candidate.name, "source_name": source["name"], "source_party": source["party"]}
                    if not choices:
                        raise ValueError("empty official roster")
                    binding = {k: contest[k] for k in ("key", "office_type", "district", "source_id")}
                    binding.update(state=state, fips=fips, choices=choices, units=sorted(set(contest["locals"]) & known_units))
                    result = official.records(contest, binding, when)
                    if ingest and result:
                        from app.services.live_updater import _write_matched_snapshots

                        matched, _ = _write_matched_snapshots(db, race, result, "official legislative import")
                        if len(matched) != len(result):
                            raise ValueError("snapshot mapping rejected")
                        report["snapshots_matched"] += len(matched)
                        if race.status != RaceStatus.CALLED:
                            race.status = RaceStatus.LIVE
                    bindings[str(race.id)] = binding
                    report["added_candidates"].extend(added)
                    report["bound"][state] += 1
                    report["positive"][state] += bool(result)
            except ValueError as exc:
                report["rejected"].append({"state": state, "contest": key, "reason": str(exc)})
    return {"election_date": official.DAY, "sources": {"IN": official.IN_BASE, "TX": official.TX_URL}, "races": bindings}, report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--database", required=True, help="SQLAlchemy URL (use a backup for rehearsal)")
    p.add_argument("--source-dir", type=Path, required=True)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--ingest", action="store_true")
    p.add_argument("--aliases", type=Path, default=Path("ingestion/official_legislative_aliases.json"))
    args = p.parse_args()
    engine = create_engine(args.database)
    with Session(engine) as db:
        aliases = json.loads(args.aliases.read_text(encoding="utf-8")) if args.aliases.exists() else {}
        config, report = bind_and_import(db, load_sources(args.source_dir), ingest=args.ingest, aliases=aliases)
        db.commit()
    if (args.source_dir / "md_county_sources.json").exists():
        config["local_sources"] = {"MD": json.loads((args.source_dir / "md_county_sources.json").read_text(encoding="utf-8"))}
    args.config.parent.mkdir(parents=True, exist_ok=True)
    temp = args.config.with_suffix(".tmp")
    temp.write_text(json.dumps(config, indent=2), encoding="utf-8")
    temp.replace(args.config)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "added_candidates"}, indent=2))
    print("Added sourced candidates:", len(report["added_candidates"]))


if __name__ == "__main__":
    main()
