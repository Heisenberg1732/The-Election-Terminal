"""Which of Israel's six districts (Machozot) each locality lies in, decided by WHERE IT IS: a locality's coordinates are placed inside the district boundaries by point-in-polygon.

Israel elects its Knesset in one nationwide constituency, so no official district total of the vote exists; the six districts are a geographic display layer. The CEC's per-locality results carry the locality's
name and code but no district and no coordinates. This module supplies the missing geography: Wikidata's Israeli localities (Hebrew label + coordinates) are placed in the district polygons of
app/static/data/israel_regions.geojson (the same boundaries the map draws), giving {normalised Hebrew name: district shape id}. A locality whose point falls outside every district polygon is assigned to the
nearest one only when it is within NEAR_DEGREES of it (a coastal or border town on the simplified boundary); otherwise it is left unassigned -- never guessed. Locality results are matched to this table by
normalised name, and any votes in a locality the table does not know stay unassigned and are counted as such (see aggregate_by_district), so the district shading never claims more than was placed.

  python -m ingestion.israel_locality_districts      # query Wikidata, write data/israel_locality_districts.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import requests
import shapely.geometry as sg
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parent.parent
REGIONS = ROOT / "app" / "static" / "data" / "israel_regions.geojson"
OUT = ROOT / "data" / "israel_locality_districts.json"
CODES_PATH = ROOT / "data" / "israel_locality_codes.json"
SPARQL = "https://query.wikidata.org/sparql"
USER_AGENT = "TheElectionTerminal/1.0 (public election map; locality gazetteer; contact via the repository owner)"
NEAR_DEGREES = 0.0                       # no nearest-district guess: a point outside every polygon stays unassigned (a boundary disagreement needs a reviewed override, not a distance)

# Direct instance-of types for Israeli localities (city, municipality, village, local/regional council seats, kibbutz, moshav, ...). The broader "human settlement" subclass query is too heavy for the public
# endpoint (its answer is cut off), so the types are listed.
LOCALITY_TYPES = "wd:Q515 wd:Q15284 wd:Q532 wd:Q5119 wd:Q486972 wd:Q2514025 wd:Q1065118 wd:Q3957 wd:Q1153796 wd:Q2023214 wd:Q15642541 wd:Q15243209 wd:Q56061"
QUERY = (
    "SELECT ?item ?he ?coord WHERE { ?item wdt:P17 wd:Q801 ; wdt:P31 ?type ; wdt:P625 ?coord ; rdfs:label ?he . "
    f'FILTER(LANG(?he) = "he") VALUES ?type {{ {LOCALITY_TYPES} }} }} LIMIT 6000'
)


def normalise(name: str) -> str:
    """Hebrew locality names differ between sources only in quotes, hyphens, spacing and a parenthetical: compare without them."""
    name = re.sub(r"\([^)]*\)", " ", name or "")
    name = re.sub(r"[\s\-־\"'׳״`’.,]+", "", name).strip()
    return name.replace("יי", "י")                      # "קריית" / "קרית": a doubled yod is only a spelling difference


def load_districts(path: Path = REGIONS) -> list[tuple[str, object]]:
    features = json.loads(path.read_text(encoding="utf-8"))["features"]
    return [(str(f["id"]), sg.shape(f["geometry"])) for f in features]


def district_for(lon: float, lat: float, districts: list[tuple[str, object]], near: float = NEAR_DEGREES) -> str | None:
    """The district whose polygon contains the point; else (only if `near` > 0) the nearest within `near` degrees; else None. The default is containment only."""
    point = sg.Point(lon, lat)
    prepared = [(shape_id, geom, prep(geom)) for shape_id, geom in districts]
    for shape_id, _geom, p in prepared:
        if p.contains(point):
            return shape_id
    best = min(((geom.distance(point), shape_id) for shape_id, geom, _ in prepared), default=None)
    return best[1] if best and best[0] <= near else None


def build_table(rows: list[tuple[str, float, float]], districts: list[tuple[str, object]]) -> dict[str, str]:
    """{normalised name: district id} from (Hebrew name, lon, lat) rows. A name that two placed localities share but in different districts is dropped as ambiguous rather than picked."""
    seen: dict[str, set[str]] = {}
    for name, lon, lat in rows:
        key = normalise(name)
        shape_id = district_for(lon, lat, districts)
        if key and shape_id:
            seen.setdefault(key, set()).add(shape_id)
    return {key: next(iter(ids)) for key, ids in seen.items() if len(ids) == 1}


def parse_point(wkt: str) -> tuple[float, float] | None:
    match = re.match(r"Point\(([-\d.]+) ([-\d.]+)\)", wkt or "")
    return (float(match.group(1)), float(match.group(2))) if match else None


def fetch_rows(attempts: int = 3) -> list[tuple[str, float, float]]:
    import time

    last: Exception | None = None
    for attempt in range(attempts):
        try:
            response = requests.get(SPARQL, params={"query": QUERY, "format": "json"}, headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"}, timeout=120)
            response.raise_for_status()
            bindings = response.json()["results"]["bindings"]
        except (requests.RequestException, ValueError, KeyError) as exc:               # a cut-off or malformed answer is retried, never half-used
            last = exc
            time.sleep(5 * (attempt + 1))
            continue
        out = []
        for binding in bindings:
            point = parse_point(binding["coord"]["value"])
            if point:
                out.append((binding["he"]["value"], point[0], point[1]))
        return out
    raise RuntimeError(f"Wikidata locality query failed: {last}")


def expected_locality_names() -> list[str]:
    """The Hebrew locality names the CEC's per-locality results use (the previous Knesset's published list: the same locality set each election), so the gazetteer can be checked against them."""
    package = requests.get("https://data.gov.il/api/3/action/package_show?id=votes-knesset", timeout=60).json()["result"]
    named = [r for r in package["resources"] if "ישובים" in r["name"] and "לפי" in r["name"]]
    newest = max(named, key=lambda r: int(re.search(r"ה-(\d+)", r["name"]).group(1)))
    names, offset = [], 0
    while True:
        batch = requests.get("https://data.gov.il/api/3/action/datastore_search", params={"resource_id": newest["id"], "limit": 1000, "offset": offset}, timeout=60).json()["result"]["records"]
        if not batch:
            return names
        names += [r["שם ישוב"] for r in batch if r.get("שם ישוב")]
        offset += 1000


def place_missing(names: list[str], table: dict[str, str], districts: list[tuple[str, object]], *, search=None, coordinates=None) -> dict[str, str]:
    """Adds the localities in `names` the table does not know, by a Wikidata search on the exact Hebrew name: a hit counts only when its label equals the name once normalised AND it has coordinates
    that fall in (or just beside) a district. Pseudo-localities (the external envelopes) are skipped. Returns the additions."""
    import time

    added: dict[str, str] = {}
    headers = {"User-Agent": USER_AGENT}
    for name in names:
        key = normalise(name)
        if not key or key in table or key in added or "מעטפות" in key:
            continue
        try:
            hits = (search or (lambda n: requests.get("https://www.wikidata.org/w/api.php", params={"action": "wbsearchentities", "search": n, "language": "he", "uselang": "he", "type": "item", "limit": 5, "format": "json"}, headers=headers, timeout=30).json().get("search", [])))(name)
            for hit in hits:
                if normalise(hit.get("label", "")) != key:
                    continue
                point = (coordinates or _item_point)(hit["id"], headers)
                shape_id = district_for(point[0], point[1], districts) if point else None
                if shape_id:
                    added[key] = shape_id
                    break
        except (requests.RequestException, ValueError, KeyError):
            continue
        time.sleep(0.4)
    return added


def _item_point(qid: str, headers: dict) -> tuple[float, float] | None:
    entity = requests.get("https://www.wikidata.org/w/api.php", params={"action": "wbgetentities", "ids": qid, "props": "claims", "format": "json"}, headers=headers, timeout=30).json()["entities"][qid]
    for claim in entity.get("claims", {}).get("P625", []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if value:
            return float(value["longitude"]), float(value["latitude"])
    return None


SPECIAL_MARKER = "מעטפות"          # "envelopes": the double-envelope / external ballots (soldiers, diplomats, prisoners ...), which have no place


def aggregate_by_district(localities, party_letters: dict[str, str], codes: dict | None = None, name_table: dict[str, str] | None = None) -> dict:
    """District standings from CEC locality (or summed-station) rows, joined by LOCALITY CODE to the CBS register (`codes`: {code: {shapeId, reason, ...}}), with a flagged fallback to the unique-name
    gazetteer (`name_table`) only for a code the register does not have.

    Every input vote lands in exactly ONE reconciliation bucket (in this priority): special (the double-envelope ballots), unresolvedParty (a list letter with no known list), outsideFootprint (a locality
    the register places outside the six districts), unmappedLocality (a code in no table), assignedByNameFallback, assigned. The buckets add up to every vote read. `diagnostics` counts, separately and
    possibly overlapping, the votes whose GEOGRAPHY could not be resolved and the votes whose PARTY could not, so a vote that is both is not double counted in the reconciliation."""
    codes = codes or {}
    name_table = name_table or {}
    by_district: dict[str, dict[str, int]] = {}
    reporting: dict[str, int] = {}
    buckets = {"assigned": 0, "assignedByNameFallback": 0, "outsideFootprint": 0, "unmappedLocality": 0, "special": 0, "unresolvedParty": 0}
    geo_unresolved = party_unresolved = 0
    unmapped: dict[str, int] = {}
    for loc in localities:
        entry = codes.get(str(loc.code))
        special = SPECIAL_MARKER in normalise(loc.name) or (entry is None and not loc.eligible_voters)
        shape_id, fallback, kind = None, False, None
        if not special:
            if entry is not None:
                shape_id = entry.get("shapeId")
                kind = None if shape_id else "outsideFootprint"
            else:
                shape_id = name_table.get(normalise(loc.name))
                fallback = shape_id is not None
                kind = None if shape_id else "unmappedLocality"
        if not special and shape_id and loc.votes_cast > 0:
            reporting[shape_id] = reporting.get(shape_id, 0) + 1
        for letters, votes in loc.votes_by_letters.items():
            party = party_letters.get(letters)
            if party is None:
                party_unresolved += votes
            if special or kind:
                geo_unresolved += votes
            if special:
                buckets["special"] += votes
            elif party is None:
                buckets["unresolvedParty"] += votes
            elif kind:
                buckets[kind] += votes
                if kind == "unmappedLocality":
                    unmapped[loc.name] = unmapped.get(loc.name, 0) + votes
            else:
                bucket = by_district.setdefault(shape_id, {})
                bucket[party] = bucket.get(party, 0) + votes
                buckets["assignedByNameFallback" if fallback else "assigned"] += votes
    return {"districts": by_district, "localitiesReporting": reporting, "buckets": buckets, "total": sum(buckets.values()), "diagnostics": {"geographyUnresolvedVotes": geo_unresolved, "partyUnresolvedVotes": party_unresolved},
            "largestUnmapped": sorted(unmapped.items(), key=lambda kv: -kv[1])[:10]}


def main() -> int:
    districts = load_districts()
    rows = fetch_rows()
    table = build_table(rows, districts)
    table.update(place_missing(expected_locality_names(), table, districts))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"source": "Wikidata (Israeli localities with coordinates), placed in israel_regions.geojson", "localities": table}, ensure_ascii=False), encoding="utf-8")
    print(f"{len(rows)} localities from Wikidata; {len(table)} placed in a district -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
