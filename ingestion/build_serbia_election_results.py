"""Builds the static data for Serbia's parliamentary elections:

  app/static/data/serbia_municipalities.geojson   145 municipalities and cities
  app/static/data/serbia_country.geojson          country outline (their union)
  app/static/data/serbia_election_results.json    lists, 2023 baseline, live 2026 count

Boundaries: geoBoundaries' Serbia level-2 file (145 units -- Serbia's 145
cities and municipalities without Kosovo, Belgrade as one unit; derived from
OpenStreetMap, ODbL). Serbia's own mapping agency (RGZ) publishes its registry of
spatial units only behind a registration, so this is the boundary source
available without one; its names are plain ASCII, so each unit's display name
is taken from RIK's own name (Cyrillic, transliterated to Latin). Boundaries
are written once; delete the geojson files to rebuild them.

Results: the Republic Electoral Commission's results service (see
app/services/serbia_rik_client.py). RIK reports 192 units; they are joined to
the boundary units by name. Several RIK units sit inside one boundary unit
and are summed: Belgrade's 17 city municipalities, Niš's five, and Vranjska
Banja, Kostolac and Sevojno inside Vranje, Požarevac and Užice. Kosovo and
Metohija (22 units), the penal institutions and abroad have no boundary and
are kept as separate "other voting units".

RIK's percentages are shares of the voters who voted, spoilt ballots included,
so its lists never add to 100. The shares written here are of the votes for the
lists, from the votes (app/services/vote_shares.py). The 3% threshold and the
majority a president needs stay on RIK's base, in the code that uses them.

Nothing is written for 2026 until RIK reports counted polling stations; the
2023 baseline is fetched once and kept in the file. Usage:
  python -m ingestion.build_serbia_election_results
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import requests
from shapely.geometry import MultiPolygon, mapping, shape
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from app.services import call_characterization as characterization
from app.services import serbia_rik_client as rik
from app.services import seat_projection, vote_projection, vote_shares
from ingestion import batch_log
from ingestion.atomic_write import atomic_write_json
from ingestion.kosovo_municipalities import NAMES as KOSOVO_NAMES
from ingestion.kosovo_municipalities import RIK_UNIT_SHAPES as KOSOVO_UNIT_SHAPES
from ingestion.serbia_lists import LISTS_2023, LISTS_2026, MINORITY_2023, NEW_PARTY_2026, PREDECESSOR_2023
from ingestion.serbia_names import fold_key, to_latin

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
SHAPES_PATH = STATIC / "serbia_municipalities.geojson"
COUNTRY_PATH = STATIC / "serbia_country.geojson"
RESULTS_PATH = STATIC / "serbia_election_results.json"
GEO_URL = (
    "https://github.com/wmgeolab/geoBoundaries/raw/9469f09/releaseData/gbOpen/SRB/ADM2/"
    "geoBoundaries-SRB-ADM2_simplified.geojson"
)
KOSOVO_GEO_URL = (
    "https://github.com/wmgeolab/geoBoundaries/raw/9469f09/releaseData/gbOpen/XKX/ADM2/"
    "geoBoundaries-XKX-ADM2_simplified.geojson"
)
ELECTION_DATE = "2026-10-25"
TOTAL_SEATS = 250
THRESHOLD_PCT = 3.0

REGION_NAMES = {
    rik.REGION_BELGRADE: "Belgrade",
    rik.REGION_VOJVODINA: "Vojvodina",
    rik.REGION_SUMADIJA_WEST: "Šumadija and Western Serbia",
    rik.REGION_SOUTH_EAST: "Southern and Eastern Serbia",
}
# RIK units that lie inside another boundary unit (matched by folded name)
INSIDE = {
    "medijana": "nis", "palilulanis": "nis", "pantelej": "nis", "crvenikrst": "nis", "niskabanja": "nis",
    "vranjskabanja": "vranje", "kostolac": "pozarevac", "sevojno": "uzice",
}
NAME_OVERRIDE = {"belgrade": "Belgrade", "nis": "Niš"}
_PREFIX_RE = re.compile(r"^(Град|Градска општина|Општина)\s+")


def rik_shape_key(unit: rik.Unit) -> str | None:
    """The boundary unit a RIK unit belongs to, or None for units with no
    boundary (penal institutions, abroad). Kosovo and Metohija's 22 units each
    have a "kosovo-<name>" shape (see ingestion/kosovo_municipalities.py)."""
    if unit.region == rik.REGION_BELGRADE:
        return "belgrade"
    if unit.region == rik.REGION_KOSOVO:
        return f"kosovo-{fold_key(unit.name)}"  # one of the 22 Kosovo and Metohija units
    if unit.region not in rik.SERBIA_REGIONS:
        return None
    key = fold_key(_PREFIX_RE.sub("", unit.name))
    return INSIDE.get(key, key)


def _round(coords, nd=4):
    if isinstance(coords[0], (int, float)):
        return [round(coords[0], nd), round(coords[1], nd)]
    return [_round(c, nd) for c in coords]


def _clockwise(geometry) -> dict:
    """GeoJSON from geoBoundaries has counter-clockwise outer rings; d3 treats
    that winding as "everything outside", so each outer ring is made clockwise."""
    polygons = list(geometry.geoms) if isinstance(geometry, MultiPolygon) else [geometry]
    oriented = [orient(p, sign=-1.0) for p in polygons]
    return mapping(MultiPolygon(oriented) if len(oriented) > 1 else oriented[0])


def _kosovo_features(by_key: dict[str, list[rik.Unit]]) -> list[dict]:
    """Kosovo and Metohija's map shapes: one per RIK unit (joined from the
    boundary municipalities RIK counts together), one per municipality RIK lists
    no unit for, and a border-only outline of the whole territory."""
    raw = requests.get(KOSOVO_GEO_URL, timeout=120).json()
    geoms = {f["properties"]["shapeName"].replace("Municipality of ", ""): shape(f["geometry"]) for f in raw["features"]}
    unknown = set(geoms) - set(KOSOVO_NAMES)
    if unknown:
        raise RuntimeError(f"Kosovo municipalities with no name: {sorted(unknown)}")
    used: set[str] = set()
    features = []

    def feature(fid: str, props: dict, geometry) -> dict:
        g = _clockwise(geometry)
        return {
            "type": "Feature", "id": fid,
            "properties": {"id": fid, "region": "Kosovo and Metohija", "kosovo": True, **props},
            "geometry": {"type": g["type"], "coordinates": _round(g["coordinates"])},
        }

    for key, units in sorted((k, u) for k, u in by_key.items() if k.startswith("kosovo-")):
        unit_fold = fold_key(units[0].name)
        shapes = KOSOVO_UNIT_SHAPES.get(unit_fold)
        if not shapes:
            raise RuntimeError(f"No boundary municipality for RIK Kosovo unit {units[0].name!r}")
        used.update(shapes)
        sq = " / ".join(KOSOVO_NAMES[n][0] for n in shapes)
        features.append(feature(key, {"name": to_latin(units[0].name).strip(), "nameSq": sq}, unary_union([geoms[n] for n in shapes])))
    for name, geom in sorted(geoms.items()):
        if name in used:
            continue
        sq, sr = KOSOVO_NAMES[name]
        features.append(feature(f"kosovo-{fold_key(name)}", {"name": sr, "nameSq": sq, "noUnit": True}, geom))
    features.append(feature("kosovo-outline", {"name": "Kosovo and Metohija", "outline": True}, unary_union(list(geoms.values()))))
    return features


def build_boundaries(units: list[rik.Unit]) -> None:
    raw = requests.get(GEO_URL, timeout=120).json()
    shape_key = lambda name: fold_key(re.sub(r"\s+(Municipality|City|Municipal\*?)$", "", name))  # noqa: E731
    by_key: dict[str, list[rik.Unit]] = defaultdict(list)
    for unit in units:
        key = rik_shape_key(unit)
        if key:
            by_key[key].append(unit)
    features = []
    for f in raw["features"]:
        key = shape_key(f["properties"]["shapeName"])
        members = by_key.get(key)
        if not members:
            raise RuntimeError(f"No RIK unit for boundary {f['properties']['shapeName']!r} ({key})")
        if key in NAME_OVERRIDE:
            name = NAME_OVERRIDE[key]  # a city RIK lists only through its city municipalities
        else:
            own = next((u for u in members if fold_key(_PREFIX_RE.sub("", u.name)) == key), members[0])
            name = to_latin(_PREFIX_RE.sub("", own.name)).strip()
        geom = _clockwise(shape(f["geometry"]))
        geom = {"type": geom["type"], "coordinates": _round(geom["coordinates"])}
        features.append({
            "type": "Feature",
            "id": key,
            "properties": {"id": key, "name": name, "region": REGION_NAMES[members[0].region]},
            "geometry": geom,
        })
    missing = {k for k in by_key if not k.startswith("kosovo-")} - {f["id"] for f in features}
    if missing:
        raise RuntimeError(f"RIK units with no boundary: {sorted(missing)}")
    features.sort(key=lambda f: f["id"])
    # the country outline is Serbia without Kosovo
    union = _clockwise(unary_union([shape(f["geometry"]) for f in features]).simplify(0.002))
    atomic_write_json(COUNTRY_PATH, {"type": "FeatureCollection", "features": [{
        "type": "Feature", "id": "SRB", "properties": {"name": "Serbia"},
        "geometry": {"type": union["type"], "coordinates": _round(union["coordinates"])},
    }]})
    features.extend(_kosovo_features(by_key))
    atomic_write_json(SHAPES_PATH, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {len(features)} map shapes")


class Agg:
    """Several RIK units summed into one boundary unit."""

    def __init__(self):
        self.electors = self.voted = self.stations_total = self.stations_processed = 0
        self.votes: dict[int, int] = defaultdict(int)
        self.as_of: str | None = None

    def add(self, r: rik.Results) -> None:
        self.electors += r.electors
        self.voted += r.voted
        self.stations_total += r.stations_total
        self.stations_processed += r.stations_processed
        for lst in r.lists:
            self.votes[lst.number] += lst.votes
        if r.as_of and (self.as_of is None or r.as_of > self.as_of):
            self.as_of = r.as_of

    def to_json(self) -> dict:
        lists = {str(n): v for n, v in sorted(self.votes.items())}
        return {
            "electors": self.electors,
            "voted": self.voted,
            "turnoutPct": round(self.voted / self.electors * 100, 2) if self.electors else None,
            "stationsTotal": self.stations_total,
            "stationsProcessed": self.stations_processed,
            "lists": lists,
            "pct": vote_shares.shares(lists),
        }


def collect(client: rik.RikClient, round_id: int, units: list[rik.Unit]) -> tuple[dict[str, Agg], dict[str, Agg]]:
    """(by boundary unit, other voting units) for one election event."""
    by_shape: dict[str, Agg] = defaultdict(Agg)
    other: dict[str, Agg] = defaultdict(Agg)
    for unit in units:
        result = client.results(round_id, unit.region, unit.id)
        key = rik_shape_key(unit)
        if key:
            by_shape[key].add(result)
        else:
            label = {rik.REGION_PENAL: "penal", rik.REGION_ABROAD: "abroad"}[unit.region]
            other[label].add(result)
    return by_shape, other


def national_json(r: rik.Results) -> dict:
    stated = vote_shares.shares({str(l.number): l.votes for l in r.lists})          # RIK's own l.pct counts spoilt ballots in the total
    return {
        "electors": r.electors,
        "voted": r.voted,
        "turnoutPct": round(r.voted / r.electors * 100, 2) if r.electors else None,
        "stationsTotal": r.stations_total,
        "stationsProcessed": r.stations_processed,
        "validBallots": r.valid,
        "invalidBallots": r.invalid,
        "asOf": r.as_of,
        "lists": {str(l.number): {"votes": l.votes, "pct": stated[str(l.number)]} for l in r.lists},
    }


def region_of_shapes() -> dict[str, str]:
    """Boundary unit id -> its region name, the stratum the projection pools a municipality's uncounted vote with."""
    if not SHAPES_PATH.exists():
        return {}
    shapes = json.loads(SHAPES_PATH.read_text(encoding="utf-8"))
    return {f["properties"]["id"]: f["properties"].get("region") or "?" for f in shapes["features"] if not f["properties"].get("outline")}


def projection_units(municipalities: dict) -> list[vote_projection.ProjectionUnit]:
    regions = region_of_shapes()
    return [
        vote_projection.ProjectionUnit(key, regions.get(key, "?"), {n: int(v) for n, v in m["lists"].items()}, m["stationsProcessed"], m["stationsTotal"])
        for key, m in municipalities.items()
    ]


def unmodelled_votes(other: dict) -> int:
    """Voters abroad / in institutions whose stations have not reported: their maximum possible vote (electors times the share of stations still to come), never guessed at."""
    total = 0.0
    for unit in (other or {}).values():
        if unit["stationsTotal"] and unit["stationsProcessed"] < unit["stationsTotal"]:
            total += unit["electors"] * (unit["stationsTotal"] - unit["stationsProcessed"]) / unit["stationsTotal"]
    return round(total)


def with_call_characterization(national: dict, contest: str, *, municipalities: dict | None = None, other: dict | None = None,
                               previous: dict | None = None, target: str = "plurality") -> dict:
    """Adds `projection` (the decision-desk call: see app/services/vote_projection.py) and `callCharacterization` (Too Early / Too Close to Call, or null -- see
    app/services/call_characterization.py) to a live 2026 national block. `contest` names the batch log. Without the municipalities there is nothing to project from, so only the
    arithmetic rule can call. `target` is "plurality" (most votes) or "majority" (more than half of the valid votes, a presidential first round)."""
    total, processed, valid = national["stationsTotal"], national["stationsProcessed"], national["validBallots"]
    fraction = processed / total if total else None
    votes = [entry["votes"] for entry in national["lists"].values()]
    batches = batch_log.record_batch(contest, f"{processed}:{valid}")
    is_final = bool(total) and processed >= total
    common = dict(live=processed > 0, is_final=is_final, counted_votes=valid, fraction_counted=fraction, batches=batches, contenders=len(votes))
    projection = None
    if municipalities:
        early = characterization.characterize(called=False, **common)
        counted = {n: entry["votes"] for n, entry in national["lists"].items()}
        units = projection_units(municipalities)
        spoilt, cast = national.get("invalidBallots") or 0, sum(counted.values())
        if target == "majority" and spoilt and cast:
            # Serbian law: a president needs more than half of those who VOTED, so spoilt ballots count against the leader (in each unit, at the national rate)
            counted["invalid"] = spoilt
            units = [replace(u, counted={**u.counted, "invalid": round(sum(u.counted.values()) * spoilt / cast)}) for u in units]
        projection = vote_projection.decide(
            vote_projection.project(units, counted, target=target, unmodelled_max=unmodelled_votes(other or {})),
            previous=(previous or {}).get("projection"),
            too_early=bool(early and early.state == characterization.TOO_EARLY),
        )
        national["projection"] = projection
    projected = bool(projection and projection["state"] == "PROJECTED")
    arithmetic = characterization.leader_decided(votes, fraction) if target == "plurality" else False
    national["callCharacterization"] = characterization.as_json(characterization.characterize(called=projected or arithmetic, **common))
    return national


def previous_seats(previous: dict) -> dict[str, int]:
    """The outgoing (December 2023) Assembly: the legal allocation applied to that election's real votes (reproduces the real 129 / 65 / 18 / 13 / 13 / 6 / 2 / 2 / 1 / 1)."""
    nat = previous["national"]
    votes = {n: v["votes"] for n, v in nat["lists"].items()}
    return seat_projection.allocate(votes, nat["voted"], seats=TOTAL_SEATS, threshold=THRESHOLD_PCT / 100, minority={str(n) for n in MINORITY_2023})


def with_seat_projection(national: dict, municipalities: dict, other: dict, previous: dict, lists: list[dict]) -> dict:
    """Adds `seats` to the live national block: each list's seats in the 250-seat Assembly -- the exact allocation once every polling station is counted, otherwise the median and the
    5th-95th percentile range over plausible final counts (app/services/seat_projection.py), with the change against the outgoing Assembly where the list is plainly the same party."""
    minority = {str(l["number"]) for l in lists if l["minority"]}
    votes = {n: entry["votes"] for n, entry in national["lists"].items()}
    final = bool(national["stationsTotal"]) and national["stationsProcessed"] >= national["stationsTotal"]
    if final:
        result = seat_projection.final_seats(votes, national["voted"], seats=TOTAL_SEATS, threshold=THRESHOLD_PCT / 100, minority=minority)
    else:
        draws = vote_projection.sample_final_votes(
            projection_units(municipalities), votes, unmodelled_max=unmodelled_votes(other), samples=800,
        )
        invalid_ratio = national["invalidBallots"] / national["validBallots"] if national["validBallots"] else 0.0
        result = seat_projection.project_seats(draws, invalid_ratio, seats=TOTAL_SEATS, threshold=THRESHOLD_PCT / 100, minority=minority)
    before = previous.get("seats") or previous_seats(previous)
    predecessor = {str(n): str(p) for n, p in PREDECESSOR_2023.items()}
    for number, entry in result.items():
        old = predecessor.get(number)
        # a list with no plainly-the-same-party predecessor held no seats before: it is a new list, so every seat it wins is a gain
        entry["previousSeats"] = before.get(old, 0) if old is not None else 0
        entry["newList"] = old is None and int(number) not in NEW_PARTY_2026
    national["seats"] = {"final": final, "total": TOTAL_SEATS, "majority": TOTAL_SEATS // 2 + 1, "thresholdPct": THRESHOLD_PCT, "lists": result}
    return national


def previous_json(client: rik.RikClient, units: list[rik.Unit]) -> dict:
    nat = client.results(rik.ROUND_2023)
    by_shape, other = collect(client, rik.ROUND_2023, units)
    return {
        "label": "December 17, 2023",
        "lists": {str(n): {"short": s, "color": c} for n, (s, c) in LISTS_2023.items()},
        "national": national_json(nat),
        "municipalities": {k: a.to_json() for k, a in sorted(by_shape.items())},
        "other": {k: a.to_json() for k, a in other.items()},
    }


def main() -> bool:
    client = rik.RikClient()
    existing = json.loads(RESULTS_PATH.read_text(encoding="utf-8")) if RESULTS_PATH.exists() else {}
    round_2026 = client.find_round(2026)
    units = client.units(round_2026 or rik.ROUND_2023)
    if not SHAPES_PATH.exists():
        build_boundaries(units)

    previous = existing.get("previous") or previous_json(client, client.units(rik.ROUND_2023))
    previous["seats"] = previous_seats(previous)
    data = {
        "electionDate": ELECTION_DATE,
        "totalSeats": TOTAL_SEATS,
        "majoritySeats": TOTAL_SEATS // 2 + 1,
        "thresholdPct": THRESHOLD_PCT,
        "pctBasis": "Each list's share of the votes for all lists",
        "roundId": round_2026,
        "lists": LISTS_2026,
        "previous": previous,
        "national": None,
        "municipalities": {},
        "other": {},
    }
    if round_2026:
        nat = client.results(round_2026)
        if nat.has_data:
            old = (existing.get("national") or {}).get("stationsProcessed")
            if old == nat.stations_processed and existing.get("municipalities"):
                data["municipalities"], data["other"] = existing["municipalities"], existing.get("other", {})
            else:
                by_shape, other = collect(client, round_2026, units)
                data["municipalities"] = {k: a.to_json() for k, a in sorted(by_shape.items())}
                data["other"] = {k: a.to_json() for k, a in other.items()}
            data["national"] = with_call_characterization(
                national_json(nat), "serbia_assembly_2026", municipalities=data["municipalities"], other=data["other"], previous=existing.get("national"),
            )
            with_seat_projection(data["national"], data["municipalities"], data["other"], previous, LISTS_2026)
    vote_shares.restate(data)          # figures carried over from an earlier run are stated on the same base
    atomic_write_json(RESULTS_PATH, data)
    state = "counting" if data["national"] else "no 2026 results yet"
    print(f"Wrote serbia_election_results.json ({state})")
    return bool(data["national"])


if __name__ == "__main__":
    main()
