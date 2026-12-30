"""Which city or township each Nebraska precinct belongs to, for the "Subdivision by: Municipality" map.

Nothing is shared out between areas: a precinct goes to one unit or to none, and a unit that cannot be proved complete has no results. The owner's choices (2026-12-24):

* **Cities follow their precinct lines** where the county publishes current outlines (Douglas, Sarpy, Lancaster, Hall): a city is drawn as the precincts where most residents are its own, so
  its edge differs a little from the legal limits and its totals include the few neighbours who vote with it.
* **Rural combinations stay grey**: "Cuming/Everett Twps" or "Arapahoe & Rural" is not one city or township.

Elsewhere a precinct is placed by its own name (a city named with a ward or number; one township), checked against the Census 2020 voting-district outline where the county has no townships
(its Census "precinct" areas may since have been redrawn). Every unit's vote must also be a believable share of its residents, so a name that means "village and countryside" is caught.

    python -m ingestion.nebraska_municipal            # report
    python -m ingestion.nebraska_municipal --write    # ingestion/nebraska_municipal_geography.json (then rebuild: python -m app.geo.municipal_boundaries 31)
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from pathlib import Path

import geopandas as gpd
from shapely.geometry import mapping
from shapely.ops import unary_union

from app.geo import load_boundaries as lb
from app.geo import precinct_boundaries
from ingestion import nebraska_sources as ns
from ingestion.atomic_write import atomic_write_json

GEOGRAPHY = Path(__file__).with_name("nebraska_municipal_geography.json")
SENATE = "13224"
# A unit's November vote for the U.S. Senate as a share of its 2020 residents (the state's is 0.39). Outside this the precinct is not that unit.
TURNOUT = (0.2, 0.68)
LOW_TURNOUT_COUNTY = 0.7        # ...but in a county that votes little (Dakota, Thurston: 0.23) the floor is this share of the county's own figure
# Towns whose own precincts do not hold the whole town, or hold countryside too: checked by hand against the Census 2020 voting districts and the county's 2026 precinct names (2026-12-24).
NOT_WHOLE = {
    ("Howard", "St. Paul"): "its 2020 ward districts hold 3,240 residents for a city of 2,416, and no other precinct takes the countryside around it",
    ("Garden", "Oshkosh"): "most of the town (472 of 809) was in the Lost Creek district in 2020, which still casts more votes than its countryside has people",
    ("Saunders", "Ashland"): "about one resident in nine was in the Ashland Rural district in 2020",
    ("Colfax", "Schuyler"): "its three 2020 districts are about one-fifth countryside, and the county's only other precincts do not take it",
    ("Cheyenne", "Sidney"): "its five 2020 districts hold about 870 rural residents, and no rural precinct takes the countryside around it",
}
# Precinct areas of a county that has merged precincts away since 2020 (a 2020 district with no 2026 successor): the area may have taken part of it,
# so it cannot be proved to be one township. Where the merged vote is accounted for elsewhere (Keith, Nuckolls, Phelps, Thayer) the areas stay.
MERGED_SINCE_2020 = {
    "Cherry": ("Cody", "Lackey", "Merriman", "Wells"),        # ten rural districts gone; three others cast about as many votes as they have residents, or more
    "Custer": ("ARNOLD", "WOODRIVER"),                        # Cliff, East Center, Elk Creek and Hayes are named by no precinct
    "Cass": ("008 - Center", "011 - Avoca", "013 - Eight Mile Grove", "014 - Nehawka"),        # the four that border Mount Pleasant, which is gone
}
METRO_MAJORITY = 0.5            # a precinct is a city's when at least this share of its residents are the city's
METRO_PURITY = 0.8              # ...and the city's precincts together must be at least this much city (less is a village with its countryside)
METRO_COVERAGE = 0.9            # ...and must hold at least this much of the city's residents
# Counties whose city precincts do not name the city, or shorten it: (city, the pattern of the names). Each is checked against the city's residents like any other.
UNNAMED_CITY_PRECINCTS = {
    "Adams": ("Hastings", r"\d\d \d-?[A-E]"), "Jefferson": ("Fairbury", r"Ward \d"), "Keith": ("Ogallala", r"(FIRST|SECOND|THIRD|FOURTH|FIFTH) WARD"),
    "Kimball": ("Kimball", r"(1ST|2ND) WARD"), "Merrick": ("Central City", r"Ward \d"), "Platte": ("Columbus", r"\d[A-E]"),
    "Butler": ("David City", r"(First|Second|Third) Ward"), "Chase": ("Imperial", r"Imperial (East|West)"), "Custer": ("Broken Bow", r"BROKEN BOW (NORTH|SOUTH)(WEST)?"),
    "Dawson": ("Lexington", r"Lex \d(st|nd|rd|th)"), "Hamilton": ("Aurora", r"W\d"), "Otoe": ("Nebraska City", r"NC\d"), "Richardson": ("Falls City", r"FC Ward \d"),
    "Red Willow": ("McCook", r"Ward \d Precinct \d"), "Wayne": ("Wayne", r"(First|Second|Third|Fourth) Ward"), "York": ("York", r"Ward \d[AB]?"),
}


# A county with a second town that shortens or splits its precinct names.
ALSO_CITY_PRECINCTS = {"Dawson": ("Cozad", r"Cozad (East|West)")}


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


class Geography:
    def __init__(self) -> None:
        cousubs = lb.load_county_subdivisions("31").to_crs(4326)
        self.counties = {r.COUNTYFP: (r.STATEFP + r.COUNTYFP, r.NAMELSADCO.removesuffix(" County")) for r in cousubs.itertuples()}
        self.county_fips = {name: fips for fips, name in self.counties.values()}
        cousubs["county"] = [self.counties[c][1] for c in cousubs["COUNTYFP"]]
        self.cousubs = cousubs
        self.township_counties = set(cousubs.loc[cousubs["LSAD"] == "44", "county"])
        points = ns.blocks()
        self.blocks = gpd.GeoDataFrame({"pop": [p[2] for p in points]}, geometry=gpd.points_from_xy([p[0] for p in points], [p[1] for p in points]), crs=4326)
        places = gpd.read_file(lb._download_and_cache("place")).to_crs(4326)
        places = places[(places["STATEFP"] == "31") & places["LSAD"].isin(["25", "47"])]
        counties = gpd.GeoDataFrame({"county": [n for _f, n in self.counties.values()]},
                                    geometry=[unary_union(list(cousubs.loc[cousubs["county"] == n, "geometry"])) for _f, n in self.counties.values()], crs=4326)
        self.county_shape = dict(zip(counties["county"], counties["geometry"]))
        # one row per (city or village, county): the unit it would be
        cities = cousubs[cousubs["LSAD"] == "25"]
        self.places: dict[tuple[str, str], dict] = {}
        for place in places.itertuples():
            for county in counties.loc[counties.intersects(place.geometry), "county"]:
                part = place.geometry.intersection(self.county_shape[county])
                if part.area < 0.02 * place.geometry.area:
                    continue
                own = cities[(cities["county"] == county) & (cities["NAME"] == place.NAME)]
                geoid = own.iloc[0]["GEOID"] if len(own) else self.county_fips[county] + place.PLACEFP
                shape = own.iloc[0]["geometry"] if len(own) else part
                self.places[(county, norm(place.NAME))] = {"geoid": geoid, "name": place.NAME, "county": county, "shape": shape, "own_subdivision": bool(len(own)),
                                                           "residents": self.residents(shape)}

    def residents(self, shape) -> int:
        hits = self.blocks.sindex.query(shape, predicate="contains")
        return int(self.blocks["pop"].to_numpy()[hits].sum())


def outlines(county: str) -> dict[str, object]:
    """normalised precinct name -> outline, from the county's own layer."""
    _url, field = ns.LAYERS[county]
    layer = gpd.read_file(ns.CACHE / f"precincts_{county.lower()}.geojson").to_crs(4326)
    out: dict[str, list] = collections.defaultdict(list)
    for name, geometry in zip(layer[field], layer.geometry.make_valid()):
        out[norm(name)].append(geometry)
    return {k: unary_union(v) for k, v in out.items()}


def metro(geography: Geography, county: str, precincts: list[str], report: dict) -> tuple[dict[str, str], dict[str, object]]:
    """(precinct -> city unit, unit -> the union of its precincts' outlines) for a county with its own layer."""
    shapes = outlines(county)
    cities = [c for (co, _n), c in geography.places.items() if co == county]
    city_points = {c["geoid"]: c["shape"] for c in cities}
    members: dict[str, list[str]] = collections.defaultdict(list)
    held: dict[str, list[float]] = collections.defaultdict(lambda: [0, 0])      # unit -> [its residents inside its precincts, all residents of its precincts]
    for name in precincts:
        key = str(int(name.split()[0])) if county == "Hall" else name
        shape = shapes.get(norm(key))
        if shape is None:
            report["no_outline"].append(f"{county}: {name}")
            continue
        hits = geography.blocks.sindex.query(shape, predicate="contains")
        inside = geography.blocks.iloc[hits]
        total = int(inside["pop"].sum())
        if not total:
            continue
        share = {geoid: int(inside.loc[inside.within(city), "pop"].sum()) for geoid, city in city_points.items() if shape.intersects(city)}
        best = max(share, key=share.get, default=None)
        if best and share[best] >= METRO_MAJORITY * total:
            members[best].append(name)
            held[best][0] += share[best]
            held[best][1] += total
    placed, drawn = {}, {}
    for city in cities:
        geoid = city["geoid"]
        if geoid not in members:
            continue
        inside, total = held[geoid]
        purity, coverage = inside / total, inside / max(1, city["residents"])
        report["metro"].append({"city": city["name"], "county": county, "precincts": len(members[geoid]), "purity": round(purity, 3), "coverage": round(coverage, 3)})
        if purity < METRO_PURITY or coverage < METRO_COVERAGE:
            report["blocked"][geoid] = f"{city['name']} ({county}): its precincts are {purity:.0%} city and hold {coverage:.0%} of its residents"
            continue
        for name in members[geoid]:
            placed[name] = geoid
        drawn[geoid] = unary_union([shapes[norm(str(int(n.split()[0])) if county == "Hall" else n)] for n in members[geoid]])
    return placed, drawn


def clean(name: str) -> str:
    """The precinct's name without its running number."""
    return " ".join(re.sub(r"^\s*\d{1,3}\s*(?:-|\.)?\s+(?=\D)|\s+\d{3}$|^\d\d\.", "", name).split())


ORDINAL = r"(?:1st|2nd|3rd|4th|5th|first|second|third|fourth|fifth)"
MARKERS = rf"\b(?:city of|village of|ward|precinct|pct|{ORDINAL})\b|\b\d+(?:-\d+)?[a-e]?\b|\b[ivx]+\b|\bw\d\b"


def named_city(geography: Geography, county: str, name: str) -> tuple[dict | None, bool]:
    """(the city or village the name is nothing but, whether the name also says it is the town itself: a ward, a number, "City")."""
    text = clean(name).lower().replace("-", " ") if not re.search(r"\d-\d", name) else clean(name).lower()
    stripped = re.sub(MARKERS, " ", text)
    # "Central City" and "South Sioux City" keep the word; "Clay Center City" adds it.
    city = geography.places.get((county, norm(stripped))) or geography.places.get((county, norm(re.sub(r"\bcity\b", " ", stripped))))
    if city is None:
        return None, False
    return city, bool(re.search(rf"(?i)\b(city|village|ward|w\d|{ORDINAL})\b|\b\d+(-\d+)?\b|\b[IVX]+$", clean(name)))


def evaluate(geography: Geography) -> tuple[dict[str, str], dict[str, object], dict]:
    """("County|precinct" -> unit GEOID, unit -> drawn outline where it follows precinct lines, report)."""
    _names, senate = ns.read_contest(SENATE)
    votes = {key: sum(v) for key, v in senate.items()}
    by_county: dict[str, list[str]] = collections.defaultdict(list)
    for county, precinct in votes:
        by_county[county].append(precinct)
    report: dict = {"metro": [], "blocked": {}, "no_outline": [], "units": {}}
    placed: dict[str, str] = {}
    drawn: dict[str, object] = {}

    vtds = gpd.read_file(precinct_boundaries._download("31")).to_crs(4326)
    vtds["county"] = [geography.counties.get(c, ("", ""))[1] for c in vtds["COUNTYFP20"]]
    vtd_shape: dict[tuple[str, str], list] = collections.defaultdict(list)
    for county, name, geometry in zip(vtds["county"], vtds["NAME20"], vtds.geometry.make_valid()):
        vtd_shape[(county, norm(re.sub(r"(?i)\b(precinct|township|twp)\b", " ", name)))].append(geometry)

    def outline_is(county: str, bare: str, unit_shape) -> bool:
        shapes = vtd_shape.get((county, bare))
        if not shapes or len(shapes) != 1:
            return False
        a = gpd.GeoSeries([shapes[0], unit_shape], crs=4326).to_crs(5070)
        return a[0].intersection(a[1]).area >= 0.9 * a[0].union(a[1]).area

    for county, precincts in by_county.items():
        if county in ns.LAYERS:
            found, shapes = metro(geography, county, precincts, report)
            placed.update({f"{county}|{p}": g for p, g in found.items()})
            drawn.update(shapes)
            continue
        here = geography.cousubs[geography.cousubs["county"] == county]
        towns = {norm(re.sub(r" (township|precinct|city|village)$", "", r.NAMELSAD)): r for r in here.itertuples() if r.LSAD != "25"}
        unnamed = UNNAMED_CITY_PRECINCTS.get(county)
        for precinct in precincts:
            key = f"{county}|{precinct}"
            city, marked = named_city(geography, county, precinct)
            bare = norm(re.sub(r"(?i)\b(township|twp|precinct|pct)\b", " ", clean(precinct)))
            town = towns.get(bare)
            for town_name, pattern in filter(None, (unnamed, ALSO_CITY_PRECINCTS.get(county))):
                if city is None and re.fullmatch(pattern, clean(precinct) if county != "Adams" else precinct.strip()):
                    city, marked = geography.places.get((county, norm(town_name))), True
            if city is not None and (marked or town is None and outline_is(county, norm(city["name"]), city["shape"])):
                placed[key] = city["geoid"]
            elif town is not None and city is None:
                others = [p for p in precincts if p != precinct and re.search(rf"(?i)\b{re.escape(town.NAME)}\b", p)]
                if not others and (county in geography.township_counties or outline_is(county, bare, town.geometry)):
                    placed[key] = town.GEOID
            elif town is not None and city is not None:                       # a village and a township or Census precinct of the same name: which outline is it?
                if outline_is(county, bare, town.geometry):
                    placed[key] = town.GEOID
                elif outline_is(county, bare, city["shape"]):
                    placed[key] = city["geoid"]

    # A city with a numbered precinct lumped with something else ("Benkelman I & Ough", "SpringRanch/Fairfield 2nd Cons") would show only part of its vote.
    for (county, _bare), city in geography.places.items():
        if county in ns.LAYERS:
            continue
        numbered = re.compile(rf"(?i)\b{re.escape(city['name'])}\s+(?:ward\s+)?(?:\d+|[ivx]+|{ORDINAL})\b")
        split = [p for p in by_county.get(county, []) if f"{county}|{p}" not in placed and numbered.search(clean(p)) and "rural" not in p.lower()]
        if split and city["geoid"] in placed.values():
            report["blocked"][city["geoid"]] = f"{county} {city['name']}: {split[0]!r} holds part of the town with something else"

    # Every unit must hold a believable number of voters for the residents it is drawn around.
    for (county, name), reason in NOT_WHOLE.items():
        geoid = geography.places[(county, norm(name))]["geoid"]
        if geoid in placed.values():
            report["blocked"][geoid] = f"{name} ({county}): {reason}"

    for county, names in MERGED_SINCE_2020.items():
        for name in names:
            geoid = placed.get(f"{county}|{name}")
            if geoid:
                report["blocked"][geoid] = f"{county} {name}: precincts around it have been merged since 2020"

    county_votes: dict[str, int] = collections.Counter()
    for (county, _precinct), count in votes.items():
        county_votes[county] += count
    floor = {c: min(TURNOUT[0], LOW_TURNOUT_COUNTY * county_votes[c] / max(1, geography.residents(geography.county_shape[c]))) for c in by_county}

    members: dict[str, list[str]] = collections.defaultdict(list)
    for key, geoid in placed.items():
        members[geoid].append(key)
    cities = {c["geoid"]: c for c in geography.places.values()}
    used_cities = [cities[g] for g in members if g in cities and g not in drawn]
    for geoid, keys in sorted(members.items()):
        if geoid in drawn:
            residents = geography.residents(drawn[geoid])
        elif geoid in cities:
            residents = cities[geoid]["residents"]
        else:
            row = geography.cousubs[geography.cousubs["GEOID"] == geoid].iloc[0]
            taken = [c["shape"] for c in used_cities if c["shape"].intersects(row["geometry"])]
            residents = geography.residents(row["geometry"].difference(unary_union(taken)) if taken else row["geometry"])
        total = sum(votes[tuple(k.split("|", 1))] for k in keys)
        ratio = total / residents if residents else 0
        report["units"][geoid] = {"precincts": [k.split("|", 1)[1] for k in keys], "county": keys[0].split("|")[0], "votes": total, "residents": residents, "ratio": round(ratio, 2),
                                  "city": cities[geoid]["name"] if geoid in cities else None}
        if not floor[keys[0].split("|")[0]] <= ratio <= TURNOUT[1]:
            report["blocked"].setdefault(geoid, f"{keys[0].split('|')[0]} {[k.split('|')[1] for k in keys][:4]}: {total} votes for {residents} residents")
    for geoid in report["blocked"]:
        for key in members.get(geoid, []):
            placed.pop(key, None)
        drawn.pop(geoid, None)
    return placed, drawn, report


def write(geography: Geography, placed: dict[str, str], drawn: dict[str, object]) -> None:
    cities = {c["geoid"]: c for c in geography.places.values()}
    atomic_write_json(GEOGRAPHY, {
        "note": "Written by python -m ingestion.nebraska_municipal --write. Which unit each precinct of the November 2026 general belongs to; cities drawn on their own, taken out of the area "
                "around them ('outlines': those that follow precinct lines).",
        "precinct_units": dict(sorted(placed.items())),
        "separate_city_geoids": sorted(g for g in set(placed.values()) if g in cities),
        "outlines": {g: mapping(shape.simplify(0.00005)) for g, shape in sorted(drawn.items())},
    })


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    ns.download()
    geography = Geography()
    placed, drawn, report = evaluate(geography)
    _names, senate = ns.read_contest(SENATE)
    total = sum(sum(v) for v in senate.values())
    held = sum(sum(senate[tuple(k.split("|", 1))]) for k in placed)
    cities = {c["geoid"] for c in geography.places.values()}
    units = set(placed.values())
    print(f"precincts placed {len(placed)} of {len(senate)}; units {len(units)} ({len(units & cities)} cities and villages); votes {held} of {total} ({held / total:.1%})")
    print("metro cities:", json.dumps(sorted(report["metro"], key=lambda r: -r["precincts"])))
    print("no outline:", report["no_outline"][:10])
    print("blocked:", len(report["blocked"]))
    for reason in report["blocked"].values():
        print("  ", reason)
    print("cities shown:", sorted(f"{report['units'][g]['city']} {report['units'][g]['ratio']}" for g in units if g in cities))
    (ns.CACHE / "placement_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    if args.write:
        write(geography, placed, drawn)
        print("wrote", GEOGRAPHY)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
