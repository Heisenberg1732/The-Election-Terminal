"""Which city or township each South Dakota precinct belongs to, for the "Subdivision by: Municipality" map.

Nothing is shared out between areas: a precinct goes to one unit or to none, and a unit that cannot be proved complete has no results. As in Nebraska (the owner's choices, 2026-12-24),
cities follow their precinct lines where current outlines exist and rural combinations stay grey.

* **Minnehaha, Lincoln and Pennington** publish current precinct outlines: a city is the precincts where most residents are its own; a township is a precinct whose outline is the township.
  Sioux Falls' and Rapid City's precincts are also known by how they are numbered (a new subdivision had no residents in 2020).
* **Towns elsewhere** are listed in TOWN_PRECINCTS with the 2020 Census voting districts their precincts continue (same numbering or names); the code checks those districts against
  the city limits. Where only a precinct's number ties it to a district, every precinct of that county must still cast a believable vote for that district's residents.
* **Townships elsewhere** are precincts named for exactly one township, whose 2020 district of that name (if there is one) has the same outline as the township.
* A county that reports a separate "Absentee Precinct" shows nothing by town: no town's count there is complete.
* Every unit's vote must also be a believable share of its residents.

    python -m ingestion.southdakota_municipal            # report
    python -m ingestion.southdakota_municipal --write    # ingestion/southdakota_municipal_geography.json (then: python -m app.geo.municipal_boundaries 46)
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
from ingestion import southdakota_sources as ss
from ingestion.atomic_write import atomic_write_json

GEOGRAPHY = Path(__file__).with_name("southdakota_municipal_geography.json")
SENATE = "14412"
TURNOUT = (0.2, 0.68)           # a unit's November vote for the U.S. Senate as a share of its 2020 residents
LOW_TURNOUT_COUNTY = 0.7        # ...but in a county that votes little the floor is this share of the county's own figure
METRO_MAJORITY = 0.5            # a precinct is a city's when at least this share of its residents are the city's
METRO_PURITY = 0.8              # ...and on current outlines the city's precincts together must be at least this much city
METRO_COVERAGE = 0.9            # ...and hold at least this much of its residents
DISTRICT_PURITY = 0.95          # stricter where the evidence is the 2020 districts
TOWNSHIP_MATCH = 0.9            # a precinct outline is a township when the two share this much of their combined area
# Counties whose precincts are named for polling places, where a voter may not belong to the place. (The counties with an absentee row are found in the results.)
VOTE_CENTERS = {"Charles Mix", "Hyde", "Oglala Lakota"}
# Counties whose precinct names list every township they hold ("KAMPESKA (RICHLAND)"), so a name alone is one township; their 2020 districts are only numbered.
NAMES_LIST_TOWNSHIPS = {"Codington"}


# county -> (city, how that county names the city's precincts). Some held nobody in 2020, so residents alone cannot place them.
NAMED_PRECINCTS = {"Minnehaha": ("Sioux Falls", r"Precinct-\d{4}"), "Lincoln": ("Sioux Falls", r"Sioux Falls .+"), "Pennington": ("Rapid City", r"Precinct \d-\d")}
# Counties where a listed town rests on precinct numbers matching the 2020 districts, and the range a precinct's vote must fall in against its district's residents.
NUMBERED_COUNTIES = {"Aurora", "Butte", "Custer", "Davison", "Deuel", "Edmunds", "Jerauld", "McCook", "Miner", "Spink"}
SAME_DISTRICT = (0.15, 0.7)
HIGH_TURNOUT_COUNTY = 1.5       # ...but in a county that votes heavily (Custer: 0.56) the ceiling is this many times the county's own figure


def district_number(name: str) -> int | None:
    found = re.search(r"#\s*(\d+)|precinct\s*0*(\d+)|^\s*(?:VTD)?[\s-]*0*(\d+)", name, re.IGNORECASE)
    return int(next(g for g in found.groups() if g is not None)) if found else None


def _group(first: int, last: int, pattern: str) -> list[str]:
    return [pattern.format(n) for n in range(first, last + 1)]


# (county, town) -> {2026 precinct: the 2020 voting districts it continues}. Checked 2026-12-24; the other county-seat towns fail (mixed with countryside, or precincts renumbered).
TOWN_PRECINCTS: dict[tuple[str, str], dict[str, list[str]]] = {
    ("Aurora", "Plankinton"): {"Precinct-7": ["precinct 7"]},
    ("Bennett", "Martin"): {"Martin City Precinct": [f"Martin Ward {n} Part of Martin City precinct" for n in (1, 2, 3)]},
    ("Butte", "Belle Fourche"): {f"Precinct-{n}": [f"Precinct {n}"] for n in range(21, 29)},
    ("Butte", "Newell"): {"Precinct-20": ["Precinct 20"]},
    # Eight city districts in 2020 (Central 1-2, NE 1-2, SE 1-2, NW 1-2), eight in 2026 (C1-C2, E1-E2, S1, S2, W1, W2); the three rural ones are unchanged.
    ("Clay", "Vermillion"): {"Precinct-C1 (Precinct-C2)": ["Vermillion precinct Central - C1", "Vermillion precinct Central - C2"],
                             "Precinct-E1 (Precinct-E2)": ["Vermillion precinct Northeast - NE1", "Vermillion precinct Northeast - NE2"],
                             "Precinct-S1": ["Vermillion precinct Southeast - SE-1"], "Precinct-S2": ["Vermillion precinct Southeast - SE-2"],
                             "Precinct-W1": ["Vermillion precinct Northwest - NW1"], "Precinct-W2": ["Vermillion precinct Northwest - NW2"]},
    ("Custer", "Custer"): {"Precinct-06": ["Custer City #6 Ward I"], "Precinct-07": ["Custer City #7 Ward II"], "Precinct-08": ["Custer City #8 Ward III"]},
    # District 17 (164 residents) is in none of the 2026 groups; the town's other districts still hold 98% of it.
    ("Davison", "Mitchell"): {"Precinct-06 (Precinct-07, Precinct-08, Precinct-09)": _group(6, 9, "mitchell precinct {:02d}"),
                              "Precinct-10 (Precinct-11, Precinct-12, Precinct-13)": _group(10, 13, "mitchell precinct {:02d}"),
                              "Precinct-14 (Precinct-15, Precinct-16)": _group(14, 16, "mitchell precinct {:02d}"),
                              "Precinct-18 (Precinct-19, Precinct-20)": _group(18, 20, "mitchell precinct {:02d}")},
    ("Deuel", "Clear Lake"): {f"Precinct-0{n}": [f"precinct {n}"] for n in (4, 5, 6)},
    ("Edmunds", "Ipswich"): {"Precinct-2": ["02 IpswichCity"]},
    ("Fall River", "Hot Springs"): {f"HS {n}": [f"HOT SPRINGS {n}"] for n in (1, 2, 3, 4)},
    ("Jerauld", "Wessington Springs"): {"Precinct-1": ["precinct 1 Wessington Springs"]},
    ("Lake", "Madison"): {f"Ward {word}": [f"Madison ward {n}"] for n, word in ((1, "One"), (2, "Two"), (3, "Three"))},
    ("McCook", "Salem"): {"Precinct-05": ["precinct 5"]},
    ("Meade", "Sturgis"): {
        "EAST STURGIS #1": ["East Sturgis"], "SOUTHEAST STURGIS #2": ["Southeast Sturgis"], "CENTRAL STURGIS #3": ["Central Sturgis"], "WEST STURGIS #4": ["West Sturgis"],
        "NORTHWEST STURGIS #5": ["Northwest Sturgis"], "RURAL STURGIS #7": ["Rural Sturgis"], "NORTHEAST STURGIS #1-A": ["Northeast Sturgis"], "SOUTH STURGIS #2A": ["South Sturgis"],
        "SOUTHWEST STURGIS #4A": ["Southwest Sturgis"], "STURGIS #5A": ["00-Sturgis"],
    },
    ("Miner", "Howard"): {f"Precinct-{n}": [f"Howard precinct {n}"] for n in (1, 2, 3)},
    ("Spink", "Redfield"): {"Precinct-09": ["precinct 9 Redfield City First & Second wards"], "Precinct-10": ["precinct 10 Redfield City Third & Fourth wards"]},
    ("Tripp", "Winner"): {
        "WINNER Consolidated SE 1ST": ["Winner Southeast 1st precinct"], "WINNER Consolidated-E 2ND": ["Winner East 2nd precinct"], "WINNER Consolidated-W 2ND": ["Winner West 2nd precinct"],
        "WINNER Consolidated-E 3RD": ["Winner East 3rd precinct"], "WINNER Consolidated-W 3RD": ["Winner West 3rd precinct"],
    },
}


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def district_key(name: str) -> str:
    """A 2020 voting district's name without the Census's "VTD" prefix."""
    return norm(re.sub(r"^\s*VTD\b", "", str(name)))


def bare_name(name: str) -> str:
    """A precinct or district name without the words that say what kind of thing it is."""
    return norm(re.sub(r"(?i)\b(vtd|precinct|pct|township|twp)\b", " ", str(name)))


def same_outline(one, other) -> bool:
    a = gpd.GeoSeries([one, other], crs=4326).to_crs(5070)
    return a[0].intersection(a[1]).area >= TOWNSHIP_MATCH * a[0].union(a[1]).area


class Geography:
    def __init__(self) -> None:
        cousubs = lb.load_county_subdivisions("46").to_crs(4326)
        self.counties = {r.COUNTYFP: (r.STATEFP + r.COUNTYFP, r.NAMELSADCO.removesuffix(" County")) for r in cousubs.itertuples()}
        self.county_fips = {name: fips for fips, name in self.counties.values()}
        cousubs["county"] = [self.counties[c][1] for c in cousubs["COUNTYFP"]]
        self.cousubs = cousubs
        points = ss.blocks()
        self.blocks = gpd.GeoDataFrame({"pop": [p[2] for p in points]}, geometry=gpd.points_from_xy([p[0] for p in points], [p[1] for p in points]), crs=4326)
        places = gpd.read_file(lb._download_and_cache("place")).to_crs(4326)
        places = places[(places["STATEFP"] == "46") & places["LSAD"].isin(["25", "43", "47"])]
        self.county_shape = {name: unary_union(list(cousubs.loc[cousubs["county"] == name, "geometry"])) for _f, name in self.counties.values()}
        # one row per (city or town, county): the unit it would be
        cities = cousubs[cousubs["LSAD"].isin(["25", "43"])]
        self.places: dict[tuple[str, str], dict] = {}
        for place in places.itertuples():
            for county, whole in self.county_shape.items():
                if not place.geometry.intersects(whole):
                    continue
                part = place.geometry.intersection(whole)
                if part.area < 0.02 * place.geometry.area:
                    continue
                own = cities[(cities["county"] == county) & (cities["NAME"] == place.NAME)]
                geoid = own.iloc[0]["GEOID"] if len(own) else self.county_fips[county] + place.PLACEFP
                shape = own.iloc[0]["geometry"] if len(own) else part
                self.places[(county, norm(place.NAME))] = {"geoid": geoid, "name": place.NAME, "county": county, "shape": shape, "residents": self.residents(shape)}
        vtds = gpd.read_file(precinct_boundaries._download("46")).to_crs(4326)
        districts: dict[tuple[str, str], list] = collections.defaultdict(list)
        bare: dict[tuple[str, str], list] = collections.defaultdict(list)
        numbered: dict[tuple[str, int], list] = collections.defaultdict(list)
        for code, name, geometry in zip(vtds["COUNTYFP20"], vtds["NAME20"], vtds.geometry.make_valid()):
            county = self.counties.get(code, ("", ""))[1]
            districts[(county, district_key(name))].append(geometry)
            bare[(county, bare_name(name))].append(geometry)
            if district_number(name) is not None:
                numbered[(county, district_number(name))].append(geometry)
        self.districts = {key: unary_union(shapes) for key, shapes in districts.items()}
        self.named_districts = {key: unary_union(shapes) for key, shapes in bare.items()}
        self.numbered_districts = {key: unary_union(shapes) for key, shapes in numbered.items()}

    def residents(self, shape) -> int:
        hits = self.blocks.sindex.query(shape, predicate="contains")
        return int(self.blocks["pop"].to_numpy()[hits].sum())


def outlines(county: str) -> dict[str, object]:
    """precinct key -> outline, from the county's own layer."""
    _url, field = ss.LAYERS[county]
    layer = gpd.read_file(ss.CACHE / f"precincts_{county.lower()}.geojson").to_crs(4326)
    out: dict[str, list] = collections.defaultdict(list)
    for name, geometry in zip(layer[field], layer.geometry.make_valid()):
        out[ss.precinct_key(name)].append(geometry)
    return {k: unary_union(v) for k, v in out.items()}


def metro(geography: Geography, county: str, precincts: list[str], report: dict) -> tuple[dict[str, str], dict[str, object]]:
    """(precinct -> unit, city unit -> the union of its precincts' outlines) for a county with its own layer."""
    shapes = outlines(county)
    cities = {c["geoid"]: c for (co, _n), c in geography.places.items() if co == county}
    members: dict[str, list[str]] = collections.defaultdict(list)
    held: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])      # unit -> [its residents inside its precincts, all residents of its precincts]
    placed, drawn, rest = {}, {}, []
    for name in precincts:
        shape = shapes.get(ss.precinct_key(name))
        if shape is None:
            report["no_outline"].append(f"{county}: {name}")
            continue
        hits = geography.blocks.sindex.query(shape, predicate="contains")
        inside = geography.blocks.iloc[hits]
        total = int(inside["pop"].sum())
        share = {geoid: int(inside.loc[inside.within(city["shape"]), "pop"].sum()) for geoid, city in cities.items() if shape.intersects(city["shape"])}
        best = max(share, key=share.get, default=None)
        town, pattern = NAMED_PRECINCTS[county]
        if re.fullmatch(pattern, name):
            best = geography.places[(county, norm(town))]["geoid"]
            share.setdefault(best, 0)
            members[best].append(name)
            held[best][0] += share[best]
            held[best][1] += total
        elif total and best and share[best] >= METRO_MAJORITY * total:
            members[best].append(name)
            held[best][0] += share[best]
            held[best][1] += total
        else:
            rest.append((name, shape))
    for geoid, names in members.items():
        city = cities[geoid]
        inside, total = held[geoid]
        purity, coverage = inside / total, inside / max(1, city["residents"])
        report["metro"].append({"city": city["name"], "county": county, "precincts": len(names), "purity": round(purity, 3), "coverage": round(coverage, 3)})
        if purity < METRO_PURITY or coverage < METRO_COVERAGE:
            report["blocked"][geoid] = f"{city['name']} ({county}): its precincts are {purity:.0%} city and hold {coverage:.0%} of its residents"
            continue
        for name in names:
            placed[name] = geoid
        drawn[geoid] = unary_union([shapes[ss.precinct_key(n)] for n in names])
    townships = geography.cousubs[(geography.cousubs["county"] == county) & (geography.cousubs["LSAD"] == "44")]
    for name, shape in rest:
        for row in townships[townships.intersects(shape)].itertuples():
            if same_outline(shape, row.geometry):
                placed[name] = row.GEOID
    return placed, drawn


def towns(geography: Geography, county: str, precincts: list[str], report: dict) -> dict[str, str]:
    """precinct -> unit for a county without its own layer."""
    placed: dict[str, str] = {}
    for (co, town), mapping_ in TOWN_PRECINCTS.items():
        if co != county:
            continue
        city = geography.places[(county, norm(town))]
        missing = [p for p in mapping_ if p not in precincts]
        shapes = [geography.districts.get((county, district_key(d))) for ds in mapping_.values() for d in ds]
        if missing or any(s is None for s in shapes):
            raise ValueError(f"{county} {town}: the list names a precinct or district that does not exist ({missing})")
        union = unary_union(shapes)
        total = geography.residents(union)
        inside = geography.residents(union.intersection(city["shape"]))
        purity, coverage = inside / max(1, total), inside / max(1, city["residents"])
        report["towns"].append({"city": town, "county": county, "purity": round(purity, 3), "coverage": round(coverage, 3)})
        if purity < DISTRICT_PURITY or coverage < METRO_COVERAGE:
            report["blocked"][city["geoid"]] = f"{town} ({county}): its 2020 districts are {purity:.0%} city and hold {coverage:.0%} of its residents"
            continue
        placed.update({p: city["geoid"] for p in mapping_})
    here = geography.cousubs[geography.cousubs["county"] == county]
    named = {norm(r.NAME): r for r in here.itertuples() if r.LSAD == "44" and (county, norm(r.NAME)) not in geography.places}
    for precinct in precincts:
        bare = bare_name(precinct)
        others = [p for p in precincts if p != precinct and bare and bare in norm(p)]
        if precinct in placed or bare not in named or others:
            continue
        district = geography.named_districts.get((county, bare))
        if same_outline(district, named[bare].geometry) if district is not None else county in NAMES_LIST_TOWNSHIPS:
            placed[precinct] = named[bare].GEOID
    return placed


def renumbered(geography: Geography, county: str, votes: dict[tuple[str, str], int]) -> list[str]:
    """The county's precincts whose vote does not fit the 2020 district(s) of the same number: any one means the numbers cannot be trusted."""
    cast = sum(count for (co, _p), count in votes.items() if co == county)
    ceiling = max(SAME_DISTRICT[1], HIGH_TURNOUT_COUNTY * cast / max(1, geography.residents(geography.county_shape[county])))
    bad = []
    for (co, precinct), count in votes.items():
        if co != county:
            continue
        shapes = [geography.numbered_districts.get((county, int(n))) for n in re.findall(r"\d+", precinct)]
        residents = sum(geography.residents(s) for s in shapes if s is not None)
        if not shapes or any(s is None for s in shapes) or not SAME_DISTRICT[0] <= count / max(1, residents) <= ceiling:
            bad.append(precinct)
    return bad


def evaluate(geography: Geography) -> tuple[dict[str, str], dict[str, object], dict]:
    """("County|precinct" -> unit GEOID, unit -> drawn outline where it follows precinct lines, report)."""
    _names, senate = ss.read_contest(SENATE)
    votes = {key: sum(v) for key, v in senate.items()}
    by_county: dict[str, list[str]] = collections.defaultdict(list)
    absentee: set[str] = set()
    for race_id in ss.contests():
        _n, rows = ss.read_contest(race_id)
        absentee |= {county for (county, precinct), v in rows.items() if "absent" in precinct.lower() and sum(v)}
    for county, precinct in votes:
        if "absent" not in precinct.lower():
            by_county[county].append(precinct)
    report: dict = {"metro": [], "towns": [], "blocked": {}, "no_outline": [], "units": {}, "absentee_counties": sorted(absentee)}
    placed: dict[str, str] = {}
    drawn: dict[str, object] = {}
    for county, precincts in by_county.items():
        if county in absentee or county in VOTE_CENTERS:
            continue
        if county in ss.LAYERS:
            found, shapes = metro(geography, county, precincts, report)
            drawn.update(shapes)
        else:
            found = towns(geography, county, precincts, report)
            if county in NUMBERED_COUNTIES and (bad := renumbered(geography, county, votes)):
                report["blocked"].update({g: f"{county}: precinct numbers do not fit the 2020 districts ({bad[:3]})" for g in found.values()})
        placed.update({f"{county}|{p}": g for p, g in found.items()})

    county_votes: dict[str, int] = collections.Counter()
    for (county, _precinct), count in votes.items():
        county_votes[county] += count
    floor = {c: min(TURNOUT[0], LOW_TURNOUT_COUNTY * county_votes[c] / max(1, geography.residents(geography.county_shape[c]))) for c in by_county}
    members: dict[str, list[str]] = collections.defaultdict(list)
    for key, geoid in placed.items():
        members[geoid].append(key)
    cities = {c["geoid"]: c for c in geography.places.values()}
    for geoid, keys in sorted(members.items()):
        county = keys[0].split("|")[0]
        if geoid in drawn:
            residents = geography.residents(drawn[geoid])
        elif geoid in cities:
            residents = cities[geoid]["residents"]
        else:
            residents = geography.residents(geography.cousubs.loc[geography.cousubs["GEOID"] == geoid, "geometry"].iloc[0])
        total = sum(votes[tuple(k.split("|", 1))] for k in keys)
        ratio = total / residents if residents else 0
        unit_name = cities[geoid]["name"] if geoid in cities else geography.cousubs.loc[geography.cousubs["GEOID"] == geoid, "NAMELSAD"].iloc[0]
        report["units"][geoid] = {"name": unit_name, "county": county, "precincts": [k.split("|", 1)[1] for k in keys], "votes": total, "residents": residents,
                                  "ratio": round(ratio, 2), "city": geoid in cities}
        if not floor[county] <= ratio <= TURNOUT[1]:
            report["blocked"][geoid] = f"{unit_name} ({county}): {total} votes for {residents} residents"
    for geoid in report["blocked"]:
        for key in members.get(geoid, []):
            placed.pop(key, None)
        drawn.pop(geoid, None)
    return placed, drawn, report


def write(geography: Geography, placed: dict[str, str], drawn: dict[str, object]) -> None:
    cities = {c["geoid"] for c in geography.places.values()}
    atomic_write_json(GEOGRAPHY, {
        "note": "Written by python -m ingestion.southdakota_municipal --write. Which unit each precinct of the November 2026 general belongs to; 'outlines' are the cities that follow precinct lines.",
        "precinct_units": dict(sorted(placed.items())),
        "separate_city_geoids": sorted(g for g in set(placed.values()) if g in cities),
        "outlines": {g: mapping(shape.simplify(0.00005)) for g, shape in sorted(drawn.items())},
    })


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    ss.download()
    geography = Geography()
    placed, drawn, report = evaluate(geography)
    _names, senate = ss.read_contest(SENATE)
    total = sum(sum(v) for v in senate.values())
    held = sum(sum(senate[tuple(k.split("|", 1))]) for k in placed)
    units = set(placed.values())
    print(f"precincts placed {len(placed)} of {len(senate)}; units {len(units)} ({sum(report['units'][g]['city'] for g in units)} cities and towns); votes {held} of {total} ({held / total:.1%})")
    for part in ("metro", "towns"):
        print(part, json.dumps(report[part]))
    print("no outline:", report["no_outline"])
    print("blocked:", len(report["blocked"]))
    for reason in report["blocked"].values():
        print("  ", reason)
    for geoid in sorted(units):
        unit = report["units"][geoid]
        print(f"   {unit['name']} ({unit['county']}) {unit['votes']} / {unit['residents']} = {unit['ratio']} from {len(unit['precincts'])}")
    (ss.CACHE / "placement_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    if args.write:
        write(geography, placed, drawn)
        print("wrote", GEOGRAPHY)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
