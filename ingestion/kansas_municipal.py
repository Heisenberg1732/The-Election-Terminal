"""Kansas municipal results: which precincts of the Secretary of State's official precinct files belong to which city or township.

Kansas publishes official precinct-level results (Excel, one file per contest, https://sos.ks.gov/elections/election-results.html), with a county, a precinct name and a
six-character VTD code. A precinct name says the city or township it is part of ("Burlington Ward 2", "Carlyle Township"); this module reads that, nothing else:

  * a precinct is placed only when its name, once ward / precinct / part / district designators are taken off, is exactly one city or exactly one township of its county
    (never the nearest name; "Clinton 51" is a city and a township, so it is not placed);
  * where the precinct's 2020 Census voting-district outline is known (the VTD code is the Census one), that outline must lie mostly inside the city or township the name gave --
    when it does not, the unit is not published;
  * a city or township is published only when every precinct that could be part of it is placed: any precinct of its county that no name places blocks the county's units unless
    its outline shows it lies elsewhere. Nothing is ever shared out between areas.

    python -m ingestion.kansas_municipal units [--write]      the cities that report separately (ingestion/kansas_municipal_geography.json, read by the boundary builder)
    python -m ingestion.kansas_municipal report                coverage by county

Johnson, Sedgwick, Shawnee and Wyandotte counties are separate sheets in each workbook with their own precinct codes; only their precinct names that say a city or township could be read
(Johnson's do: "Olathe Precinct 0101", "Aubry Township Precinct 01"); Sedgwick's are bare numbers and Wyandotte's codes ("KC14-16") and are left out.
"""
from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "cache" / "kansas_precinct"
GEOGRAPHY = ROOT / "ingestion" / "kansas_municipal_geography.json"
STATE = "20"
JOHNSON = "20091"      # its sheet always writes "<Township> Township Precinct nn" for a township, so "<Name> Precinct nn" is the city of that name
BASE = "https://sos.ks.gov/elections/"
DIRECTIONS = {"north", "south", "east", "west", "n", "s", "e", "w", "northeast", "northwest", "southeast", "southwest", "ne", "nw", "se", "sw", "central", "upper", "lower"}
NOISE = re.compile(r"\b(?:ward|wd|precinct|pct|prec|part|enclave|exclave|exclaves|district|dist|voting|fld|zn|block|city|twp|township)\b")
CODE = re.compile(r"^(?:[hcsbdwp]\d{1,3}[a-z]?|cc\d|\d+[a-z]{0,3}|[a-z])$")


def fold(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower().replace("'", "")).strip()


def strip_designators(text: str) -> str:
    """A precinct label without its ward / precinct / part / enclave / house-district codes: "burlington ward 2 exclave 2" -> "burlington"."""
    words = [w for w in NOISE.sub(" ", text).split() if not CODE.match(w)]
    return " ".join(words)


class Names:
    """The cities and townships of each county, by name, from the Census layers the map is drawn from."""

    def __init__(self):
        import geopandas as gpd
        import shapely
        from app.geo import load_boundaries as lb

        self.shapely = shapely
        counties = lb.load_counties(state_fips=STATE)
        self.county_name = dict(zip(counties["GEOID"], counties["NAME"]))
        self.county_fips = {fold(n): f for f, n in self.county_name.items()}
        subs = lb.load_county_subdivisions(STATE)
        subs = subs[(subs["ALAND"] > 0) & (subs["COUSUBFP"] != "00000")]
        self.subs = subs
        places = gpd.read_file(lb._download_and_cache("place")).to_crs(epsg=4326)
        places = places[(places["STATEFP"] == STATE) & (places["LSAD"] == "25") & (places["ALAND"] > 0)]
        pieces = gpd.overlay(places[["NAME", "PLACEFP", "ALAND", "geometry"]], counties[["GEOID", "geometry"]].rename(columns={"GEOID": "county_fips"}).to_crs(epsg=4326),
                             how="intersection", keep_geom_type=True)
        self.pieces = pieces[shapely.area(pieces.geometry.values) > 1e-9].copy()
        self.independent_cities: set[str] = set()
        self.cities: dict[str, dict[str, str]] = collections.defaultdict(dict)       # county fips -> folded name -> city geoid (county part)
        self.townships: dict[str, dict[str, str]] = collections.defaultdict(dict)    # county fips -> folded name -> township geoid
        for _, r in self.pieces.iterrows():
            self.cities[r["county_fips"]][fold(r["NAME"])] = r["county_fips"] + r["PLACEFP"]
        for _, r in subs.iterrows():
            county = r["STATEFP"] + r["COUNTYFP"]
            if r["LSAD"] == "25":
                self.cities[county][fold(r["NAME"])] = r["GEOID"]               # a city the Census treats as its own subdivision lies outside every township
                self.independent_cities.add(r["GEOID"])
            else:
                self.townships[county][fold(r["NAMELSAD"]).removesuffix(" township").strip() if r["LSAD"] == "44" else fold(r["NAMELSAD"])] = r["GEOID"]

    def place(self, county: str, label: str, *, unqualified_is_city: bool = False) -> tuple[str, str] | None:
        """("city" | "township", geoid) when the label names exactly one city or township of the county, else None."""
        text = fold(label)
        if not text:
            return None
        cities, townships = self.cities.get(county, {}), self.townships.get(county, {})
        says_township = bool(re.search(r"\b(?:township|twp)\b", text))
        says_ward = bool(re.search(r"\b(?:ward|wd)\b", text))
        says_city = bool(re.search(r"\bcity\b", text))          # "Oberlin City Precinct 1", "Lone Elm City": the word city says it is the city, not a township of the same name
        head = re.split(r"\b(?:township|twp)\b", text)[0] if says_township else text
        direction = re.compile(r"^(?:%s)\s+" % "|".join(sorted(DIRECTIONS, key=len, reverse=True)))
        # most specific reading first: "dodge city precinct 07" is Dodge City (the city), not Dodge (a township), because "city" is part of the name
        loose = strip_designators(head)
        keep_city = re.sub(r"\s+", " ", re.sub(r"\b(?:ward|wd|precinct|pct|prec|part|enclave|exclave|exclaves|district|dist|voting|fld|zn|block|twp|township)\b", " ", head))
        keep_city = " ".join(w for w in keep_city.split() if not CODE.match(w) or w == "city")
        trailing = re.compile(r"\s+(?:%s)$" % "|".join(sorted(DIRECTIONS, key=len, reverse=True)))
        ordered = [b for b in (keep_city, loose, direction.sub("", keep_city), direction.sub("", loose), trailing.sub("", loose), trailing.sub("", direction.sub("", loose))) if b]
        for base in dict.fromkeys(ordered):
            found: set[tuple[str, str]] = set()
            if says_township:
                if base in townships:
                    found.add(("township", townships[base]))
            elif says_ward or says_city:
                if base in cities:
                    found.add(("city", cities[base]))
            else:
                if base in cities:
                    found.add(("city", cities[base]))
                if base in townships:
                    found.add(("township", townships[base]))
            if len(found) == 1:
                return next(iter(found))
            if len(found) > 1:
                if unqualified_is_city and not says_township:
                    return next(f for f in found if f[0] == "city")
                return None
        return None


def vtd_shapes():
    """{(county fips, six-character VTD code): shape}: the 2020 Census voting districts the precinct map is drawn from."""
    from shapely.geometry import shape

    collection = json.loads((ROOT / "data" / "precinct_geo" / f"{STATE}.json").read_bytes())
    return {(f["properties"]["county_fips"], f["properties"]["code"]): shape(f["geometry"]) for f in collection["features"]}


def unit_shapes(names: Names, separate_cities: set[str]):
    """{geoid: shape} of every city part that reports separately and of every township with those cities taken out of it."""
    shapely = names.shapely
    shapes = {}
    cities = {}
    for _, r in names.pieces.iterrows():
        geoid = r["county_fips"] + r["PLACEFP"]
        if geoid in separate_cities and geoid not in names.independent_cities:
            cities.setdefault(r["county_fips"], []).append(r.geometry)
            shapes[geoid] = r.geometry
    for _, r in names.subs.iterrows():
        if r["LSAD"] == "25":
            shapes[r["GEOID"]] = r.geometry                                   # always its own unit
    for _, r in names.subs.iterrows():
        county = r["STATEFP"] + r["COUNTYFP"]
        if r["LSAD"] != "25":
            shapes[r["GEOID"]] = shapely.difference(r.geometry, shapely.union_all(cities[county])) if cities.get(county) else r.geometry
    return shapes


def party_code(value: str | None) -> str | None:
    text = (value or "").strip().upper()
    return {"DEMOCRATIC": "DEM", "DEMOCRAT": "DEM", "DEM": "DEM", "REPUBLICAN": "REP", "REP": "REP", "LIBERTARIAN": "LIB", "LIB": "LIB"}.get(text, text or None)


def clean_name(value: str) -> str:
    """"Coover, Don" -> "Don Coover" (the House sheets print last name first); a Governor ticket ("A / B") and every other name is left as printed."""
    text = re.sub(r"\s+", " ", str(value).strip())
    if "/" not in text and text.count(",") == 1:
        last, first = (x.strip() for x in text.split(","))
        if first.lower() not in {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}:
            return f"{first} {last}"
    return text


RACES = (
    (re.compile(r"governor", re.I), "GOV"),
    (re.compile(r"(?:united states|u\.?s\.?) senate", re.I), "SEN"),
    (re.compile(r"(?:united states house of representatives|us rep)\s*(\d+)\s*$", re.I), "HOUSE"),
    (re.compile(r"attorney general", re.I), "AG"),
    (re.compile(r"secretary of state|^sos$", re.I), "SOS"),
    (re.compile(r"state treasurer", re.I), "TREAS"),
    (re.compile(r"commissioner of insurance", re.I), "INS"),
)


def race_key(label: str) -> tuple[str, str | None] | None:
    """("GOV" | "SEN" | "HOUSE" | "AG" | "SOS" | "TREAS" | "INS", district) of a sheet's race label, or None for a contest this map does not carry."""
    text = re.sub(r"^(?:DEM|REP|LIB|NON)\s+", "", (label or "").strip())
    for pattern, code in RACES:
        m = pattern.search(text)
        if m:
            return code, (m.group(1) if code == "HOUSE" else None)
    return None


def _vote(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None       # "REDACTED" (a precinct too small to publish) is not a count


def read_workbook(kind: str):
    """Everything one official workbook says: (contests, vtd) where
    contests = {(race, district, party | None): {"choices": [name...], "rows": {(county, precinct): {name: votes | None}}}}  (party only in a primary), and
    vtd = {(county, precinct): VTD code} for the main sheet's precincts ("" for the Johnson County sheet, which has no codes)."""
    import openpyxl

    path = CACHE / f"2026-{kind}-Precinct-Level-Results.xlsx"
    primary = kind.startswith("Primary")
    book = openpyxl.load_workbook(path, read_only=True)
    contests: dict[tuple, dict] = {}
    vtd: dict[tuple[str, str], str] = {}

    def contest(key):
        return contests.setdefault(key, {"choices": [], "rows": {}})

    def canonical(c, name):
        """One person printed two ways ("Steven A Hohe", "Steven A. Hohe") is one choice."""
        for known in c["choices"]:
            if fold(known) == fold(name):
                return known
        c["choices"].append(name)
        return name

    for i, row in enumerate(book[book.sheetnames[0]].iter_rows(values_only=True)):
        if not i or not row[0]:
            continue
        county, precinct, race, name, party, votes, code = row[:7]
        key = race_key(race)
        vtd[(county, precinct)] = str(code)
        if key is None:
            continue
        c = contest((key[0], key[1], party_code(party) if primary else None))
        name = canonical(c, clean_name(name))
        c["rows"].setdefault((county, precinct), {})[name] = _vote(votes)
    for sheet in book.sheetnames[1:]:
        if sheet.lower() != "johnson":
            continue
        rows = list(book[sheet].iter_rows(values_only=True))
        head = next(i for i, r in enumerate(rows) if any(isinstance(x, str) and x.strip().upper() == "PRECINCT NAME" for x in r))
        col = next(j for j, x in enumerate(rows[head]) if isinstance(x, str) and x.strip().upper() == "PRECINCT NAME")
        first = next(i for i in range(head + 1, len(rows)) if isinstance(rows[i][col], str) and any(_vote(x) is not None or x == "REDACTED" for x in rows[i][col + 1:]))
        header = rows[head:first]
        names, labels = header[-1], header[0]
        parties = header[1] if len(header) == 3 else None
        for r in rows[first:]:
            precinct = r[col]
            if not isinstance(precinct, str) or precinct.strip().upper() == "COUNTY TOTALS":
                continue
            vtd.setdefault(("Johnson", precinct), "")
            for j in range(col + 1, len(names)):
                if names[j] is None or labels[j] is None:
                    continue
                key = race_key(str(labels[j]))
                if key is None:
                    continue
                label = str(labels[j]).strip()
                party = party_code(parties[j]) if parties and parties[j] else party_code(label.split()[0]) if label.split()[0].upper() in {"DEM", "REP"} else None
                c = contest((key[0], key[1], party if primary else None))
                name = canonical(c, clean_name(names[j]))
                c["rows"].setdefault(("Johnson", precinct), {})[name] = _vote(r[j])
    return contests, vtd


def read_workbooks(kind: str = "General-Election-Governor"):
    """{(county name, precinct name): vtd code} of every precinct the workbook lists, Johnson County's included."""
    return read_workbook(kind)[1]


def assignments(names: Names, precincts: dict[tuple[str, str], str]) -> dict[tuple[str, str], tuple[str, str] | None]:
    out = {}
    for (county, precinct), _vtd in precincts.items():
        fips = names.county_fips.get(fold(county))
        out[(county, precinct)] = names.place(fips, precinct) if fips else None
    return out


EXEMPT = re.compile(r"\b(?:enclave|exclave|exclaves)\b", re.I)       # tiny detached pieces: the Census outlines cannot tell whether a speck is in or out, so only their names are used


def evaluate(names: Names, precincts: dict[tuple[str, str], str], separate: set[str] | None = None, *, johnson: bool = False):
    """Which cities and townships may be published. Returns (placed, blocked, why): placed {(county, precinct): (kind, geoid)}, blocked {geoid: reason}.

    A unit is blocked when one of its own precincts' outlines lies mostly outside it, or when a precinct that no name places could be inside it (its outline overlaps the unit,
    or its outline is not known at all and so it could be anywhere in the county)."""
    placed = {}
    for (county, precinct) in precincts:
        fips = names.county_fips.get(fold(county))
        hit = names.place(fips, precinct, unqualified_is_city=(fips == JOHNSON)) if fips else None
        if hit:
            placed[(county, precinct)] = hit
    if separate is None:
        separate = {geoid for (kind, geoid) in placed.values() if kind == "city"}
    shapes = unit_shapes(names, separate)
    vtds = vtd_shapes()
    blocked: dict[str, str] = {}
    by_county: dict[str, list[str]] = collections.defaultdict(list)
    for geoid in shapes:
        by_county[geoid[:5]].append(geoid)
    unplaced_unknown: dict[str, list[str]] = collections.defaultdict(list)
    for (county, precinct), code in precincts.items():
        fips = names.county_fips.get(fold(county))
        if fips is None:
            continue
        outline = vtds.get((fips, code))
        hit = placed.get((county, precinct))
        if hit:
            unit = shapes.get(hit[1])
            if unit is None:
                blocked[hit[1]] = f"{precinct!r}: no outline for the unit"
            elif outline is not None and not EXEMPT.search(precinct) and outline.area and outline.intersection(unit).area / outline.area < 0.5:
                blocked[hit[1]] = f"{precinct!r}: outline mostly outside it"
            continue
        if outline is None:
            unplaced_unknown[fips].append(precinct)
            continue
        for geoid in by_county[fips]:
            overlap = outline.intersection(shapes[geoid]).area
            if outline.area and overlap / outline.area > 0.02:
                blocked.setdefault(geoid, f"{precinct!r} is not placed by its name and lies partly in it")
    for fips, labels in unplaced_unknown.items():
        for geoid in by_county[fips]:
            blocked.setdefault(geoid, f"{len(labels)} precinct(s) of the county ({labels[0]!r}...) are not placed by name and have no known outline")
    return placed, blocked, shapes


def separate_cities(names: Names) -> list[str]:
    """Cities with precincts of their own in either 2026 workbook: they report apart from the township around them."""
    found: set[str] = set()
    for kind in ("General-Election-Governor", "Primary-Election-Governor"):
        placed, _blocked, _shapes = evaluate(names, read_workbooks(kind))
        found |= {g for k, g in placed.values() if k == "city"}
    return sorted(found)


def units(argv: list[str]) -> None:
    names = Names()
    cities = separate_cities(names)
    print(f"{len(cities)} cities report separately")
    if "--write" in argv:
        GEOGRAPHY.write_text(json.dumps({
            "note": "Kansas cities that have precincts of their own in the Secretary of State's official 2026 precinct files (python -m ingestion.kansas_municipal units --write); "
                    "the boundary builder draws each as its own area and takes it out of the township around it.",
            "separate_city_geoids": cities}, indent=1) + "\n", encoding="utf-8")
        print("wrote", GEOGRAPHY)


def report(argv: list[str]) -> None:
    names = Names()
    main = read_workbooks()
    placed, blocked, shapes = evaluate(names, main)
    separate = {g for k, g in placed.values() if k == "city"}
    publishable = {g for g in shapes if g not in blocked and any(v[1] == g for v in placed.values())}
    print(f"{len(placed)} of {len(main)} precinct names place on a city or township; {len(separate)} cities report separately")
    print(f"{len(shapes)} areas on the map, {len(publishable)} with results that can be published, {len(blocked)} blocked")
    if "--bad" in argv:
        for (county, precinct), _c in sorted(main.items()):
            if (county, precinct) not in placed:
                print("  not placed:", county, "|", precinct)
    if "--blocked" in argv:
        for g, why in sorted(blocked.items())[:60]:
            print("  blocked", g, why)


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "report"
    if command == "report":
        report(sys.argv[2:])
    elif command == "units":
        units(sys.argv[2:])
    else:
        raise SystemExit(f"unknown command {command}")
