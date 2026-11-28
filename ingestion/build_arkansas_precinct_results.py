"""Map Arkansas's official Tally CSV exports onto the SOS precinct polygons.

No county totals, vote-center totals, or unmatched locations are distributed over
precincts. Each stage/date is independent. Only contests already represented in
the terminal are imported; the report lists all other source contests and gaps.

python -m ingestion.build_arkansas_precinct_results --dry-run
python -m ingestion.build_arkansas_precinct_results --apply

The defaults use the verified public downloads in output/research. A later export
can be supplied with --source-dir. This is an importer, not an election-night poller.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path

from sqlalchemy.orm import joinedload

from app.models.election import Candidate, ElectionType, Office, OfficeType, PrecinctSnapshot, Race, RaceStatus, ResultSnapshot

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "output/research/precinct_files_2026-11-17"
OUTPUT = ROOT / "data/precinct_geo/05_2026.json"
REPORT = ROOT / "output/audits/arkansas_precincts_2026/import_report.json"
SOURCE_NAME = "Arkansas Secretary of State - Tally ENR"
GEOMETRY_URL = "https://gis.arkansas.gov/arcgis/rest/services/FEATURESERVICES/Boundaries/FeatureServer/11"
EVENTS = (
    ("general", date(2026, 11, 3), "https://arkansas.tally-enr.com/"),
    ("primary", date(2026, 3, 3), "https://arkansas.tally-enr.com/#election=7f77a178-af02-40ec-92db-c5cc50882c68"),
    ("runoff", date(2026, 3, 31), "https://arkansas.tally-enr.com/#election=b412bdef-f97a-45bc-b3ec-6761d28caf9e"),
)
ALIASES = ROOT / "ingestion/arkansas_precinct_aliases.json"


def words(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z]+|[0-9]+", text))


def label(value: str) -> str:
    """Formatting equivalence only; retain district/part codes and place names."""
    text = words(value)
    text = re.sub(r"\b(?:precinct|precicnt|precint|pct|ward|wd)\b", " ", text)
    text = re.sub(r"\bp\s*(?=\d)", "", text)
    text = re.sub(r"\bw\s*(?=\d)", "", text)
    text = re.sub(r"\bmount\b", "mt", text)
    text = re.sub(r"\bsaint\b", "st", text)
    return "".join(str(int(x)) if x.isdigit() else x for x in text.split())


def alternate_labels(value: str) -> set[str]:
    """Published ordinal/name variants, considered only after a full-label match.

    A name shared by two numbered precincts remains ambiguous. No substring or
    nearest-name match is allowed. Seat suffixes are retained here.
    """
    clean = re.sub(r"^\s*(?:precinct|pct)\s*", "", value, flags=re.I)
    variants = {value, re.sub(r"^\s*\d+\s*[- ]\s*(?=[A-Za-z])", "", clean)}
    return {label(x) for x in variants if label(x)}


class PrecinctCrosswalk:
    def __init__(self, collection: dict, aliases: dict | None = None):
        self.features: dict[str, list[dict]] = defaultdict(list)
        self.exact: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.alternate: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.numeric: dict[tuple[str, int], set[str]] = defaultdict(set)
        self.by_objectid: dict[str, str] = {}
        self.aliases = aliases or {}
        groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for feature in collection["features"]:
            p = feature["properties"]
            county = "05" + str(p["county_fips"]).zfill(3)[-3:]
            # Same published precinct code can have several disconnected polygons.
            groups[(county, words(p["precinct_code_1"] or p["precinct"]))].append(feature)
        for (county, _), features in groups.items():
            native_id = min(int(f["properties"]["objectid"]) for f in features)
            geoid = f"{county}AR{native_id}"
            self.features[geoid] = features
            for feature in features:
                p = feature["properties"]
                self.by_objectid[str(p["objectid"])] = geoid
                key = words(p["county_name"])
                for name in {p["precinct"], p["precinct_code_1"]} - {None, ""}:
                    self.exact[(key, label(name))].add(geoid)
                    number = re.fullmatch(r"(?:precinct|pct|p)?\s*(\d+)", name.strip(), re.I)
                    if number:
                        self.numeric[(key, int(number[1]))].add(geoid)
                    for alias in alternate_labels(name):
                        self.alternate[(key, alias)].add(geoid)

    def resolve(self, county: str, name: str) -> tuple[str | None, str]:
        key = words(county)
        reviewed = self.aliases.get(key, {}).get(name)
        if reviewed:
            target = reviewed["geometry_name"]
            hits = self.exact.get((key, label(target)), set())
            return (next(iter(hits)), "reviewed_alias") if len(hits) == 1 else (None, "invalid_alias")
        hits = self.exact.get((key, label(name)), set())
        if len(hits) == 1:
            return next(iter(hits)), "published_label"
        if hits:
            return None, "ambiguous"
        hits = set().union(*(self.alternate.get((key, x), set()) for x in alternate_labels(name)))
        # Some counties print a descriptive caption after the native numeric
        # precinct code (Lonoke: "010 MAGNESS TWP", GIS: "010"). A numeric
        # source code can match only a GIS field that is itself a numeric code.
        number = re.match(r"^(?:(?:precinct|pct|p)\s*)?(\d+)(?:\s+|jp\d|\s*-\s*[a-z])", name.strip(), re.I)
        if number:
            hits |= self.numeric.get((key, int(number[1])), set())
        return (next(iter(hits)), "published_name") if len(hits) == 1 else (None, "ambiguous" if hits else "unmatched")

    def geometry(self) -> dict:
        import shapely
        from shapely.geometry import mapping, shape
        from app.geo.display_geometry import _clockwise, simplify_coverage

        ids = sorted(self.features)
        geometries = [shapely.union_all([shape(f["geometry"]) for f in self.features[geoid]]) for geoid in ids]
        simplified = simplify_coverage(geometries, 0.0004, grid=0.00001)
        features = []
        unsimplified = []
        for geoid, geom, original in zip(ids, simplified, geometries):
            if geom.is_empty or geom.geom_type not in {"Polygon", "MultiPolygon"}:
                # A very small real source precinct can disappear on the
                # display precision grid. Retain its original polygon.
                geom = _clockwise(original)
                unsimplified.append(geoid)
            if geom.is_empty or geom.geom_type not in {"Polygon", "MultiPolygon"} or geom.area <= 0:
                raise ValueError(f"Invalid source geometry for {geoid}")
            originals = self.features[geoid]
            p = originals[0]["properties"]
            name = p["precinct"]
            features.append({"type": "Feature", "geometry": mapping(geom), "properties": {
                "fips": geoid, "name": f"Precinct {name}" if name.isdigit() else name,
                "code": p["precinct_code_1"], "county_fips": geoid[:5], "county_name": p["county_name"],
                "kind": "precinct", "source_objectids": [f["properties"]["objectid"] for f in originals],
                "boundary_edit_dates": sorted({f["properties"]["edit_date"] for f in originals if f["properties"]["edit_date"]}),
            }})
        return {"type": "FeatureCollection", "features": features, "meta": {
            "vintage": "Arkansas SOS maintained precinct boundaries; individual edit dates vary",
            "source_url": GEOMETRY_URL, "election_year": 2026, "identifier_scheme": "county FIPS + AR + source object ID",
            "unsimplified_small_precincts": unsimplified,
        }}


def contest_identity(title: str) -> tuple[str, str | None, str | None] | None:
    """Exact office/district identity, separate from election date and primary party."""
    text = re.sub(r" special election.*$", "", words(title))
    party = None
    match = re.match(r"^(rep|republican|dem|democratic|lib|ind) (.*)$", text)
    if match:
        party = {"republican": "REP", "democratic": "DEM"}.get(match[1], match[1].upper())
        text = match[2]
    text = re.sub(r"\bdist\b", "district", text)
    for pattern, office in [
        (r"(?:u s|us|united states) congress district (\d+)", "HOUSE"),
        (r"state representative district (\d+)", "STATE_LEG_LOWER"),
        (r"state (?:senate|senator) district (\d+)", "STATE_LEG_UPPER"),
        (r"issue no (\d+)", "BALLOT_MEASURE"),
    ]:
        match = re.fullmatch(pattern, text)
        if match:
            return office, str(int(match[1])), party
    offices = {
        "u s senate": "SENATE", "us senate": "SENATE", "united states senator": "SENATE",
        "governor": "GOVERNOR", "lieutenant governor": "LIEUTENANT_GOVERNOR", "lt governor": "LIEUTENANT_GOVERNOR",
        "attorney general": "ATTORNEY_GENERAL", "secretary of state": "SECRETARY_OF_STATE",
        "auditor of state": "AUDITOR", "state auditor": "AUDITOR", "state treasurer": "TREASURER",
        "comm of state lands": "LANDS", "commissioner of state lands": "LANDS",
    }
    return (offices[text], None, party) if text in offices else None


def race_identity(race: Race) -> tuple[str, str | None, str | None]:
    return office_identity(race.office, race.party)


def office_identity(office: Office, party: str | None) -> tuple[str, str | None, str | None]:
    kind = office.type.value
    district = office.district
    if kind == "OTHER_STATEWIDE":
        title = words(office.title or "").removeprefix("arkansas ")
        result = contest_identity(title)
        kind = result[0] if result else "OTHER_STATEWIDE:" + title
    if kind in {"HOUSE", "STATE_LEG_LOWER", "STATE_LEG_UPPER", "BALLOT_MEASURE"}:
        digits = re.search(r"\d+", district or "")
        district = str(int(digits[0])) if digits else district
    return kind, district, (party.upper() if party else None)


def candidate_name(value: str, ballot: bool = False) -> str:
    if ballot:
        text = words(value)
        if re.match(r"^(?:for|yes)\b", text):
            return "Yes"
        if re.match(r"^(?:against|no)\b", text):
            return "No"
    text = re.sub(r"^(?:(?:REP|DEM|LIB|IND|NP|R|D)\s+)+", "", value.strip(), flags=re.I)
    return re.sub(r"^(?:(?:state\s+)?(?:representative|senator|rep\.?|sen\.?|justice|judge|jp)\s+)+", "", text, flags=re.I)


def person_key(value: str) -> str:
    value = re.sub(r'"[^"]*"', "", value)
    tokens = words(candidate_name(value)).split()
    tokens = [t for t in tokens if len(t) > 1]
    if tokens and tokens[-1] in {"jr", "sr", "ii", "iii", "iv"}:
        tokens.pop()
    return " ".join(tokens)


@lru_cache(maxsize=1)
def _candidate_aliases():
    alias_file = ROOT / "ingestion/arkansas_candidate_aliases.json"
    return json.loads(alias_file.read_text(encoding="utf-8"))["aliases"]


def match_candidate(race, value):
    key = person_key(value)
    key = person_key(_candidate_aliases().get(key, key))
    active = [c for c in race.candidates if not c.withdrawn]
    hits = [c for c in active if person_key(c.name) == key]
    if len(hits) == 1:
        return hits[0]
    # The source often prints a middle name omitted by the terminal. Require
    # identical first AND last names and a unique person in this exact contest.
    tokens = key.split()
    if not hits and len(tokens) >= 2:
        hits = [c for c in active if len(person_key(c.name).split()) >= 2
                and person_key(c.name).split()[0] == tokens[0] and person_key(c.name).split()[-1] == tokens[-1]]
    return hits[0] if len(hits) == 1 else None


def _seed_source_race(db, office, source_rows, election_date, stage, party, *, apply, temporary_id):
    """A real, explicitly named source contest missing from this office's menu.

    Candidate names/parties come from the source, not a general-election roster
    copied into a primary. General nonpartisan/unknown-party contests are refused.
    """
    ballot = office.type == OfficeType.BALLOT_MEASURE
    choices = {}
    for row in source_rows:
        name = candidate_name(row["Candidate Name"], ballot)
        prefix = re.match(r"^(REP|DEM|LIB|IND|NP)\s+", row["Candidate Name"], re.I)
        choice_party = party or (prefix[1].upper() if prefix else (name.upper() if ballot else None))
        if not name or not choice_party:
            return None
        choices[row["Candidate ID"]] = (name, choice_party)
    race = Race(office=office, election_type=ElectionType.GENERAL if stage == "general" else ElectionType.PRIMARY,
                election_date=election_date, party=party, is_runoff=stage == "runoff", is_special=False, status=RaceStatus.LIVE)
    if apply:
        db.add(race)
        db.flush()
    else:
        race.id = temporary_id
    for i, (name, choice_party) in enumerate(choices.values(), 1):
        candidate = Candidate(name=name, party=choice_party, withdrawn=False, incumbent=False)
        race.candidates.append(candidate)
        if not apply:
            candidate.id = temporary_id * 100 - i
    if apply:
        db.flush()
    return race


def import_event(db, rows: list[dict], crosswalk: PrecinctCrosswalk, election_date: date,
                 stage: str, source_url: str, *, apply: bool = False, now=None) -> dict:
    if (stage, election_date) not in {(s, d) for s, d, _ in EVENTS}:
        raise ValueError("Unsupported Arkansas election stage/date")
    now = now or datetime.now(timezone.utc)
    races = db.query(Race).join(Office).options(joinedload(Race.office), joinedload(Race.candidates)).filter(
        Office.state_fips == "05", Race.election_date == election_date).all()
    lookup = defaultdict(list)
    for race in races:
        lookup[race_identity(race)].append(race)
    contests = defaultdict(list)
    for row in rows:
        contests[row["Contest ID"]].append(row)
    report = {"stage": stage, "election_date": str(election_date), "source_url": source_url,
              "races": [], "outside_terminal_scope": [], "unmatched_locations": [], "rejected": [], "new_races": [], "special_race_flags": []}
    # A special and a regular term can be on the same ballot. Identify the
    # existing special by its complete candidate cohort before matching regular
    # races. Never attach Brian's regular tally to Kara's unexpired-term race.
    special_existing_ids = set()
    for source_rows in contests.values():
        if "special election" not in words(source_rows[0]["Contest Name"]):
            continue
        identity = contest_identity(source_rows[0]["Contest Name"])
        choices = {candidate_name(r["Candidate Name"]) for r in source_rows}
        hits = [r for r in lookup.get(identity, []) if len(r.candidates) == len(choices)
                and all(match_candidate(r, name) is not None for name in choices)]
        if len(hits) == 1:
            race = hits[0]
            special_existing_ids.add(race.id)
            if not race.is_special:
                report["special_race_flags"].append({"race_id": race.id, "previous": False, "source_contest": source_rows[0]["Contest Name"]})
                if apply:
                    race.is_special = True
    snapshots = []
    owned_headlines = {x[0] for x in db.query(ResultSnapshot.race_id).filter(
        ResultSnapshot.race_id.in_([r.id for r in races]),
        ResultSnapshot.source_provider == "ArkansasTallyPrecinctImport").distinct()}
    touched = set()
    for contest_id, source_rows in contests.items():
        title = source_rows[0]["Contest Name"]
        identity = contest_identity(title)
        if stage == "general" and identity and identity[2] is not None:
            report["rejected"].append({"contest": title, "reason": "primary contest cannot populate general results"})
            continue
        if stage == "general" and identity:
            identity = identity[:2] + (None,)
        special = "special election" in words(title)
        targets = [r for r in lookup.get(identity, []) if (bool(r.is_special) or r.id in special_existing_ids) == special] if identity else []
        if not targets and identity and not special and (stage == "general" or identity[2] is not None):
            # Only reuse an office already in the application. Local offices
            # have no matching identity and cannot become statewide races.
            offices = db.query(Office).filter(Office.state_fips == "05").all()
            matching = [o for o in offices if office_identity(o, identity[2]) == identity]
            if len(matching) == 1:
                seeded = _seed_source_race(db, matching[0], source_rows, election_date, stage, identity[2],
                                           apply=apply, temporary_id=-1 - len(report["new_races"]))
                if seeded:
                    targets = [seeded]
                    races.append(seeded)
                    lookup[identity].append(seeded)
                    report["new_races"].append({"race_id": seeded.id, "contest_id": contest_id, "contest": title,
                                                "candidates": [{"name": c.name, "party": c.party} for c in seeded.candidates]})
        if not targets:
            report["outside_terminal_scope"].append({"id": contest_id, "title": title, "identity": identity})
            continue
        if len(targets) != 1:
            report["rejected"].append({"contest": title, "reason": "ambiguous race", "race_ids": [r.id for r in targets]})
            continue
        race = targets[0]
        if race.id in touched:
            report["rejected"].append({"contest": title, "reason": "multiple source contests for race", "race_id": race.id})
            continue
        touched.add(race.id)
        ballot = race.office.type == OfficeType.BALLOT_MEASURE
        candidates = {}
        for row in {r["Candidate ID"]: r for r in source_rows}.values():
            sid = row["Candidate ID"]
            if sid in candidates:
                continue
            name = candidate_name(row["Candidate Name"], ballot)
            candidate = match_candidate(race, name)
            if candidate is None:
                report["rejected"].append({"contest": title, "reason": "candidate not uniquely matched", "name": name, "race_id": race.id})
                continue
            candidates[sid] = candidate
        source_candidates = {r["Candidate ID"] for r in source_rows}
        if source_candidates != set(candidates):
            continue  # Never load only one side of a contest or silently invent candidates.
        groups = defaultdict(list)
        county_totals = {}
        for row in source_rows:
            location = row["Location Name"]
            if " - " not in location:
                county_totals[(words(location), row["Candidate ID"])] = int(row["Candidate Votes"])
                continue
            county, name = location.split(" - ", 1)
            groups[(county, row["Location ID"], name)].append(row)
        # Verify source subtotals before trying to put any of them on a map.
        sums = Counter()
        for (county, _, _), group in groups.items():
            for row in group:
                sums[(words(county), row["Candidate ID"])] += int(row["Candidate Votes"])
        differences = [{"county": key[0], "candidate_id": key[1], "precinct_sum": value,
                        "county_total": county_totals.get(key)} for key, value in sums.items()
                       if key in county_totals and county_totals[key] != value]
        if differences:
            report["rejected"].append({"contest": title, "reason": "precinct totals do not reconcile with county totals", "differences": differences})
            continue
        if apply and (race.id in owned_headlines or any(r["race_id"] == race.id for r in report["new_races"])):
            # A newly sourced race also needs its actual headline/county tally;
            # existing races' totals and calls are deliberately left alone.
            db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id,
                ResultSnapshot.source_provider == "ArkansasTallyPrecinctImport").delete(synchronize_session=False)
            for candidate_sid, candidate in candidates.items():
                relevant = [r for r in source_rows if " - " not in r["Location Name"] and r["Candidate ID"] == candidate_sid]
                all_votes = sum(int(r["Candidate Votes"]) for r in relevant)
                all_total = sum(int(r["Total Votes"]) for r in relevant)
                for county_row in [None, *relevant]:
                    votes = all_votes if county_row is None else int(county_row["Candidate Votes"])
                    total = all_total if county_row is None else int(county_row["Total Votes"])
                    progress = min((int(r["Precincts Reporting"]) / int(r["Total Precincts"]) for r in relevant if int(r["Total Precincts"]) > 0), default=0)
                    db.add(ResultSnapshot(race_id=race.id, candidate_id=candidate.id, county_fips=None if county_row is None else county_row["Location ID"],
                                          votes=votes, vote_pct=votes / total if total else None, pct_reporting=progress, timestamp=now,
                                          is_final=False, reporting_basis="precincts", source_provider="ArkansasTallyPrecinctImport"))
        aggregated = {}
        for (county, location_id, name), group in groups.items():
            geoid, reason = crosswalk.resolve(county, name)
            if geoid is None:
                report["unmatched_locations"].append({"contest": title, "county": county, "location_id": location_id, "precinct": name, "reason": reason,
                                                       "votes": sum(int(r["Candidate Votes"]) for r in group)})
                continue
            if {r["Candidate ID"] for r in group} != source_candidates or len(group) != len(source_candidates):
                report["rejected"].append({"contest": title, "precinct": name, "reason": "incomplete or duplicate candidate rows"})
                continue
            votes = {candidates[r["Candidate ID"]].id: int(r["Candidate Votes"]) for r in group}
            if any(v < 0 for v in votes.values()):
                report["rejected"].append({"contest": title, "precinct": name, "reason": "negative votes"})
                continue
            totals = {int(r["Total Votes"]) for r in group}
            if len(totals) != 1 or next(iter(totals)) < sum(votes.values()):
                report["rejected"].append({"contest": title, "precinct": name, "reason": "inconsistent source denominator"})
                continue
            p = group[0]
            total_precincts = int(p["Total Precincts"])
            pct = min(1.0, int(p["Precincts Reporting"]) / total_precincts) if total_precincts > 0 else 0.0
            slot = aggregated.setdefault(geoid, {"votes": Counter(), "total": 0, "pct": 1.0, "locations": []})
            slot["votes"].update(votes)
            slot["total"] += next(iter(totals))
            slot["pct"] = min(slot["pct"], pct)
            slot["locations"].append({"county": county, "id": location_id, "name": name, "match": reason})
        for geoid, slot in aggregated.items():
            for candidate_id, votes in slot["votes"].items():
                snapshots.append({"race_id": race.id, "precinct_geoid": geoid, "candidate_id": candidate_id, "votes": votes,
                                  "vote_pct": votes / slot["total"] if slot["total"] else None,
                                  "pct_reporting": slot["pct"], "timestamp": now, "is_final": False,
                                  "winner": None, "source_name": SOURCE_NAME, "source_url": source_url})
        report["races"].append({"race_id": race.id, "contest_id": contest_id, "contest": title,
                                "source_locations": len(groups), "mapped_precincts": len(aggregated),
                                "mapped_votes": sum(sum(s["votes"].values()) for s in aggregated.values()),
                                "crosswalk": {k: v["locations"] for k, v in aggregated.items()}})
    if apply and snapshots:
        ids = {s["race_id"] for s in snapshots}
        db.query(PrecinctSnapshot).filter(PrecinctSnapshot.race_id.in_(ids), PrecinctSnapshot.source_name == SOURCE_NAME).delete(synchronize_session=False)
        db.bulk_insert_mappings(PrecinctSnapshot, snapshots)
        db.flush()
    report["snapshot_rows"] = len(snapshots)
    report["races_without_source_results"] = [r.id for r in races if r.id not in {x["race_id"] for x in report["races"]}]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--geometry-only", action="store_true")
    parser.add_argument("--prepared-geometry", type=Path, help="Reuse a geometry artifact with a matching source SHA256")
    args = parser.parse_args(argv)
    if args.apply and args.dry_run:
        parser.error("choose --apply or --dry-run")
    boundary_bytes = (args.source_dir / "arkansas_official_precinct_boundaries.geojson").read_bytes()
    boundary_hash = hashlib.sha256(boundary_bytes).hexdigest()
    collection = json.loads(boundary_bytes)
    del boundary_bytes
    aliases = json.loads(ALIASES.read_text(encoding="utf-8")) if ALIASES.exists() else {}
    crosswalk = PrecinctCrosswalk(collection, aliases)
    from app.db import SessionLocal
    from ingestion.atomic_write import atomic_write_json

    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "applied": args.apply,
              "boundary_source": GEOMETRY_URL, "geometry_units": len(crosswalk.features), "events": []}
    document = None
    if args.apply or args.geometry_only:
        if args.prepared_geometry:
            document = json.loads(args.prepared_geometry.read_bytes())
            if (document.get("meta", {}).get("boundary_source_sha256") != boundary_hash
                or {f["properties"]["fips"] for f in document["features"]} != set(crosswalk.features)
                or len(document["features"]) != len(crosswalk.features)):
                raise ValueError("Prepared geometry does not match the boundary source")
        else:
            document = crosswalk.geometry()
        document["meta"]["boundary_source_sha256"] = boundary_hash
    if not args.geometry_only:
        with SessionLocal() as db:
            try:
                for stage, election_date, url in EVENTS:
                    path = args.source_dir / f"arkansas_2026_{stage}_full_election.csv"
                    if not path.exists():
                        report["events"].append({"stage": stage, "missing_file": str(path)})
                        continue
                    with path.open(encoding="utf-8-sig", newline="") as f:
                        rows = list(csv.DictReader(f))
                    result = import_event(db, rows, crosswalk, election_date, stage, url, apply=args.apply)
                    result["source_file_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                    report["events"].append(result)
                    print(stage, len(result["races"]), "races;", result["snapshot_rows"], "rows;", len(result["rejected"]), "rejections", flush=True)
                if args.apply:
                    db.commit()
                else:
                    db.rollback()
            except BaseException:
                db.rollback()
                raise
    # Prepare geometry before touching the database, but publish it only after
    # a successful transaction. A rejected import must not switch map vintages.
    if document is not None:
        atomic_write_json(OUTPUT, document)
        print(f"Published {len(document['features'])} official precinct geometries", flush=True)
    atomic_write_json(REPORT, report)
    print(f"Report: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
