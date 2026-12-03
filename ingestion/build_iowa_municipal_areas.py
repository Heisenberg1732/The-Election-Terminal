"""Works out Iowa's municipal map areas, and which result label of each 2026 election belongs to which area.

Inputs, all official: the Legislative Services Agency's precinct polygons, Census 2020 block populations, Census city and county-subdivision boundaries, and the Secretary of State's precinct results.

1. Cities (split by county) and the rest of each township are the units a precinct can hold. Census block populations say who lives in which precinct and unit; a precinct and a unit are tied when at
   least 20 residents -- and over 2% of the precinct's or 5% of the unit's -- are in both. Everything tied together is one area. No vote is ever divided.
2. A result label ("4SE", "CF 2-1") is matched to a precinct polygon by its name, checked against what the ballot itself proves: a township trustee race is only on the ballot of precincts holding
   that township, and a state House race only on precincts inside that district. Where the polygon names are wrong or the county has redrawn since, the correction is written out below.

Writes ingestion/iowa_municipal_areas.json and the areas' 2020 Census populations into data/municipal_population.json. Run: python -m ingestion.build_iowa_municipal_areas [--report]
Then: python -m app.geo.municipal_boundaries 19 && python -m ingestion.iowa_municipal --apply
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import urllib.request
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely
from scipy.optimize import linear_sum_assignment

from app.geo import iowa_municipal_boundaries as geo
from app.geo import load_boundaries as lb
from ingestion import iowa_clarity
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "output" / "iowa_build"
BLOCKS_URL = "https://www2.census.gov/geo/tiger/TIGER2020/TABBLOCK20/tl_2020_19_tabblock20.zip"
POPULATION = ROOT / "data" / "municipal_population.json"
METRES = 26915
MIN_SHARED, MIN_OF_PRECINCT, MIN_OF_UNIT = 20, 0.02, 0.05

# ---- corrections, each checked against the township races, the vote counts and the precinct's residents ------------------------------------------------------------------------
# county -> result label -> precinct ids. Two or more ids: the county has combined those precincts since the polygons were drawn.
GENERAL_FIXES: dict[str, dict[str, list[str]]] = {
    "Black_Hawk": {**{f"CF {w}-{p}": [f"X{w}0{p}"] for w in range(1, 6) for p in range(1, 4)}, **{f"WL {w}-{p}": [f"W{w}0{p}"] for w in range(1, 6) for p in range(1, 7)}},      # by official name
    # Cherokee: the polygons' names are rotated -- the ballots' township races show which shape is which.
    "Cherokee": {"#1 Cherokee Ward 1": ["018-005"], "#2 Cherokee Ward 2": ["018-006"], "#3 Cherokee Ward 3": ["018-007"], "#4 Cherokee": ["018-002"], "#5 Aurelia": ["018-003"],
                 "#6 Quimby": ["018-004"], "#7 Marcus": ["018-001"]},
    "Des_Moines": {"PCT BHJ": ["029-012"], "PCT MYF": ["029-011"], "PCT FM": ["029-014"], "PCT CC": ["029-017"], "PCT WB": ["029-009"], "PCT PW": ["029-010"]},                  # initials
    "Linn": {"Fairfax": ["057-019"], "Fairfax Township": ["057-018"]},
    "Marion": {"Knoxville Township": ["063-007"], "Knoxville Three/Knoxville School": ["063-018"]},                                                                              # names swapped
    "Scott": {"(BF) Buffalo City": ["082-013"], "(BU) Buffalo Township": ["082-012"]},
    "Tama": {"Chelsea": ["086-012", "086-011"]},
    "Warren": {"Allen 2": ["091-001"], "Norwalk 6": ["091-031"], "Norwalk 4/Greenfield 2": ["091-029", "091-005"], "Greenfield 3/4 AND LINCOLN 3": ["091-006", "091-007", "091-013"]},
}
# A precinct with no 2020 residents of its own (built since) joins the city it is named for.
JOIN_CITY = {"052-055": "Coralville"}                                                                    # Johnson CV.09
# Counties redrawn since the polygons: every precinct that votes on one township's offices is counted together.
MERGE_BY_TOWNSHIP_BALLOT = {"Tama"}
# Result lines that are slivers of other precincts with a handful of votes and no geography of their own: left out, and disclosed with the county's totals.
UNPLACED = {"GENERAL": {"Jasper": ["KO", "LS", "MMV"]}, "PRIMARY": {}}
# county -> primary label -> the general labels it covers (only where the names alone do not settle it)
PRIMARY_FIXES: dict[str, dict[str, list[str]]] = {
    # The June counts under these two township lines cannot be the November township precincts alone (more votes than November in one, almost none in the other): city and township are counted together.
    "Clinton": {"CAMANCHE 1": ["CAM1"], "CAMANCHE 2": ["CAM2"], "CAMANCHE TWP": ["CAMT", "CAM2"], "DEWITT 1": ["DEW1"], "DEWITT 2": ["DEW2"], "DEWITT TWP": ["DEWT", "DEW1"]},
    "Jasper": {"Colfax": ["COLFAX 1", "COLFAX 2", "COLFAX 3"]},
    "Mahaska": {"Precinct 2 - Leighton": ["LCRC"], "Precinct 4 - Beacon": ["BCH"]},
    "Marion": {"KNOXVILLE THREE": ["Knoxville Three/Knoxville School"], "KNOXVILLE TOWNSHIP": ["Knoxville Township"]},
    "Muscatine": {"W TWP": ["WILTON TOWNSHIP"], "WC": ["WILT CTY"]},
}


def key(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


NUMBER_WORDS = {"first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6"}
FILLER = {"precinct", "pct", "prec", "township", "townships", "twp", "twps", "city", "town", "of", "and", "corp", "no", "pt"}


def tokens(text: str) -> list[str]:
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.lower().replace("'", ""))
    out = []
    for word in re.findall(r"[a-z]+|\d+", text):
        if word.isdigit():
            out.append(str(int(word)))
            continue
        word = NUMBER_WORDS.get(word, word)
        if word not in FILLER:
            out.append("w" if word == "ward" else word)
    return out


def name_score(a: str, b: str) -> float:
    """0-100: how alike a result label and a precinct name are."""
    first, second = tokens(a), tokens(b)
    if first == second or "".join(first) == "".join(second):
        return 100
    if sorted(first) == sorted(second):
        return 98
    numbers_a, numbers_b = [t for t in first if t.isdigit()], [t for t in second if t.isdigit()]
    words_a, words_b = {t for t in first if not t.isdigit() and t != "w"}, {t for t in second if not t.isdigit() and t != "w"}

    def hit(word: str, others: set[str]) -> bool:
        return any(word == other or (len(word) >= 3 and (other.startswith(word) or word.startswith(other))) for other in others)

    words = (sum(hit(w, words_b) for w in words_a) + sum(hit(w, words_a) for w in words_b)) / max(1, len(words_a) + len(words_b)) if words_a or words_b else 1
    if numbers_a == numbers_b:
        numbers = 1.0
    elif numbers_a and numbers_b and (numbers_a[:len(numbers_b)] == numbers_b or numbers_b[:len(numbers_a)] == numbers_a or numbers_a[-len(numbers_b):] == numbers_b or numbers_b[-len(numbers_a):] == numbers_a):
        numbers = 0.7
    else:
        numbers = 0.0 if numbers_a and numbers_b else 0.5
    return 90 * words * 0.65 + 90 * numbers * 0.35


TOWNSHIP_RACE = re.compile(r"(.+?)\s+(?:Township|Twp\.?)\s+(?:Trustee|Clerk)", re.I)
HOUSE_RACE = re.compile(r"State Representative\s*(?:-\s*)?(?:District|Dist\.?)\s*0*(\d+)", re.I)


def ballots(county: dict) -> tuple[list[str], dict[str, set[str]], dict[str, set[int]], collections.Counter]:
    """(labels, label -> townships whose offices it votes on, label -> state House districts, label -> votes cast for the top statewide race)."""
    labels: set[str] = set()
    townships, districts, votes = collections.defaultdict(set), collections.defaultdict(set), collections.Counter()
    for contest in iowa_clarity.contests(county):
        township, house = TOWNSHIP_RACE.match(contest["title"]), HOUSE_RACE.search(contest["title"])
        for label, tally in contest["precincts"]:
            labels.add(label)
            if township:
                townships[label].add(key(township.group(1)))
            if house:
                districts[label].add(int(house.group(1)))
            if contest["title"].startswith("United States Senator"):
                votes[label] += sum(tally)
    return sorted(labels), townships, districts, votes


class Ground:
    """Who lives where: precinct polygons, the city and township pieces, and the 2020 residents the two share."""

    def __init__(self):
        WORK.mkdir(parents=True, exist_ok=True)
        self.precincts = geo.precincts().to_crs(METRES)
        counties = lb.load_counties(state_fips="19").to_crs(METRES)
        self.county_fips = {key(n): g for n, g in zip(counties["NAME"], counties["GEOID"])}
        self.county_name = dict(zip(counties["GEOID"], counties["NAME"]))
        subdivisions = lb.load_county_subdivisions("19")
        subdivisions = subdivisions[(subdivisions["ALAND"] > 0) & (subdivisions["COUSUBFP"] != "00000")].to_crs(METRES)
        places = gpd.read_file(lb._download_and_cache("place"))
        places = places[(places["STATEFP"] == "19") & (places["LSAD"] == "25")].to_crs(METRES)
        cities = gpd.overlay(places[["NAME", "PLACEFP", "geometry"]], counties[["GEOID", "geometry"]].rename(columns={"GEOID": "county_fips"}), how="intersection", keep_geom_type=True)
        cities = cities[cities.area > 3e4].copy()
        cities["uid"], cities["label"], cities["kind"] = "C" + cities["county_fips"] + cities["PLACEFP"], cities["NAME"], "city"
        towns = subdivisions.copy()
        towns["geometry"] = shapely.difference(towns.geometry.values, shapely.union_all(places.geometry.values))
        towns = towns[towns.area > 2e5].copy()
        towns["uid"], towns["label"], towns["kind"], towns["county_fips"] = "T" + towns["GEOID"], towns["NAME"], "township", "19" + towns["COUNTYFP"]
        columns = ["uid", "label", "kind", "county_fips", "geometry"]
        self.units = gpd.GeoDataFrame(pd.concat([cities[columns], towns[columns]], ignore_index=True), crs=METRES)
        self.unit = {r.uid: (r.label, r.kind, r.county_fips) for r in self.units.itertuples()}
        shared = self._residents()
        self.shared = shared
        self.precinct_people = shared.groupby("pid")["people"].sum().to_dict()
        self.unit_people = shared.groupby("uid")["people"].sum().to_dict()
        self.units_in: dict[str, dict[str, int]] = collections.defaultdict(dict)
        for row in shared.itertuples():
            self.units_in[row.pid][row.uid] = int(row.people)
        house = lb._download_and_cache("sldl")
        house = gpd.read_file(house)
        house = house[house["STATEFP"] == "19"].to_crs(METRES)
        inside = self.precincts[["pid", "geometry"]].copy()
        inside["geometry"] = inside.representative_point()
        joined = gpd.sjoin(inside, house[["SLDLST", "geometry"]], predicate="within")
        self.house_district = {r.pid: int(r.SLDLST) for r in joined.itertuples()}

    def _residents(self) -> pd.DataFrame:
        archive = WORK / "tl_2020_19_tabblock20.zip"
        if not archive.exists():
            with urllib.request.urlopen(BLOCKS_URL, timeout=900) as response:
                archive.with_suffix(".tmp").write_bytes(response.read())
            archive.with_suffix(".tmp").replace(archive)
        blocks = pyogrio.read_dataframe(f"/vsizip/{archive.as_posix()}/tl_2020_19_tabblock20.shp", columns=["GEOID20", "POP20", "INTPTLAT20", "INTPTLON20"], read_geometry=False)
        blocks = blocks[blocks["POP20"] > 0]
        points = gpd.GeoDataFrame(blocks, geometry=gpd.points_from_xy(blocks["INTPTLON20"].astype(float), blocks["INTPTLAT20"].astype(float)), crs=4326).to_crs(METRES)
        points = gpd.sjoin(points, self.precincts[["pid", "geometry"]], how="left", predicate="within").drop(columns="index_right")
        points = points[~points.index.duplicated()]
        if points["pid"].isna().any():
            raise ValueError("Census blocks fall outside every precinct")
        points = gpd.sjoin(points, self.units[["uid", "geometry"]], how="left", predicate="within")
        points = points[~points.index.duplicated()].dropna(subset=["uid"])
        return points.groupby(["pid", "uid"])["POP20"].sum().reset_index().rename(columns={"POP20": "people"})


def fixed_precincts(ground: Ground, county: str, wanted: list[str]) -> list[str]:
    """A fix names precinct ids, or (Black Hawk) the code inside the official name."""
    out = []
    own = ground.precincts[ground.precincts["CoName"].map(key) == key(county)]
    by_name = dict(zip(own["name"], own["pid"]))
    for item in wanted:
        if re.fullmatch(r"\d{3}-\d{3}", item):
            out.append(item)
        else:
            out.append(by_name[f"Precinct {item}"])
    if not set(out) <= set(own["pid"]):
        raise ValueError(f"{county}: a fix names a precinct outside the county: {wanted}")
    return out


def match_general(ground: Ground, county: str, data: dict) -> tuple[dict[str, list[str]], dict[str, str]]:
    """label -> precinct ids, and label -> how sure ('fixed', 'ballot', 'name', 'check')."""
    labels, townships, districts, _ = ballots(data)
    own = ground.precincts[ground.precincts["CoName"].map(key) == key(county)]
    fixes = {label: fixed_precincts(ground, county, wanted) for label, wanted in GENERAL_FIXES.get(county, {}).items()}
    if set(fixes) - set(labels):
        raise ValueError(f"{county}: fixes name labels the results no longer have: {sorted(set(fixes) - set(labels))}")
    taken = {p for wanted in fixes.values() for p in wanted}
    free = [(p, n) for p, n in zip(own["pid"], own["name"]) if p not in taken]
    unplaced = set(UNPLACED["GENERAL"].get(county, []))
    rest = [label for label in labels if label not in fixes and label not in unplaced]
    if len(rest) != len(free):
        raise ValueError(f"{county}: {len(rest)} result labels for {len(free)} precincts; add a fix")
    present = {p: {key(ground.unit[u][0]) for u, n in ground.units_in[p].items() if n >= 5} for p, _ in free}
    rural = {p: {key(ground.unit[u][0]) for u, n in ground.units_in[p].items() if ground.unit[u][1] == "township" and n >= 15} for p, _ in free}
    score = np.zeros((len(rest), len(free)))
    for i, label in enumerate(rest):
        for j, (pid, name) in enumerate(free):
            value = name_score(label, name)
            if districts[label] and ground.house_district.get(pid) not in districts[label]:
                value -= 150
            if townships[label]:
                found = sum(t in present[pid] for t in townships[label]) / len(townships[label])
                value += 60 * found - 40 * (1 - found) - 15 * min(len(rural[pid] - townships[label]), 3)
            score[i, j] = value
    matched, sure = dict(fixes), {label: "fixed" for label in fixes}
    for i, j in zip(*linear_sum_assignment(-score)):
        label, (pid, name) = rest[i], free[j]
        matched[label] = [pid]
        proven = bool(townships[label]) and townships[label] <= present[pid]
        sure[label] = "ballot" if proven else "name" if name_score(label, name) >= 80 else "check"
        if districts[label] and ground.house_district.get(pid) not in districts[label]:
            raise ValueError(f"{county}: {label!r} votes in House district {sorted(districts[label])} but {name!r} is in {ground.house_district.get(pid)}")
    return matched, sure


class Groups:
    def __init__(self):
        self.parent: dict = {}

    def find(self, item):
        while self.parent.setdefault(item, item) != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def join(self, a, b):
        self.parent[self.find(a)] = self.find(b)


def group_precincts(ground: Ground, general: dict[str, dict], matches: dict[str, dict], extra: list[list[str]]) -> Groups:
    groups = Groups()
    for pid in ground.precincts["pid"]:
        groups.find(("p", pid))
    for row in ground.shared.itertuples():
        if row.people >= MIN_SHARED and (row.people > MIN_OF_PRECINCT * ground.precinct_people[row.pid] or row.people > MIN_OF_UNIT * ground.unit_people[row.uid]):
            groups.join(("p", row.pid), ("u", row.uid))
    for county, matched in matches.items():
        for wanted in matched.values():
            for other in wanted[1:]:
                groups.join(("p", wanted[0]), ("p", other))
    for pid, city in JOIN_CITY.items():
        county = ground.precincts.set_index("pid").loc[pid, "CoName"]
        (uid,) = [u for u, (label, kind, fips) in ground.unit.items() if label == city and kind == "city" and fips == ground.county_fips[key(county)]]
        groups.join(("p", pid), ("u", uid))
    for county in MERGE_BY_TOWNSHIP_BALLOT:
        _, townships, _, _ = ballots(general[county])
        voting = collections.defaultdict(list)
        for label, names in townships.items():
            for township in names:
                voting[township] += matches[county][label]
        for township, pids in voting.items():
            for other in pids[1:]:
                groups.join(("p", pids[0]), ("p", other))
            for uid, (label, kind, fips) in ground.unit.items():
                if kind == "township" and key(label) == township and fips == ground.county_fips[key(county)] and ground.unit_people.get(uid, 0) >= MIN_SHARED:
                    groups.join(("p", pids[0]), ("u", uid))
    for pids in extra:
        for other in pids[1:]:
            groups.join(("p", pids[0]), ("p", other))
    return groups


def match_primary(ground: Ground, county: str, general: dict, primary: dict, matched: dict[str, list[str]]) -> tuple[dict[str, list[str]], list[tuple]]:
    """primary label -> the general labels it covers; plus the rows to look at (label, general label, score, primary/general vote ratio against the county's)."""
    labels, _, districts, votes = ballots(primary)
    general_labels, _, general_districts, general_votes = ballots(general)
    general_labels = [g for g in general_labels if g in matched]
    names = dict(zip(ground.precincts["pid"], ground.precincts["name"]))
    fixes = PRIMARY_FIXES.get(county, {})
    used = {g for wanted in fixes.values() for g in wanted}
    unplaced = set(UNPLACED["PRIMARY"].get(county, []))
    rest = [label for label in labels if label not in fixes and label not in unplaced]
    free = [g for g in general_labels if g not in used]

    def likeness(label: str, other: str) -> float:
        polygons = [] if county in GENERAL_FIXES and county != "Warren" else [names[p] for p in matched[other]]          # corrected counties: polygon names are not to be trusted
        value = max(name_score(label, name) for name in [other, *polygons])
        if districts[label] and general_districts[other] and not districts[label] & general_districts[other]:
            value -= 150
        return value

    score = np.array([[likeness(label, other) for other in free] for label in rest])
    out = {label: list(wanted) for label, wanted in fixes.items()}
    if rest:
        for i, j in zip(*linear_sum_assignment(-score)):
            out[rest[i]] = [free[j]]
        for i, label in enumerate(rest):
            if label not in out:
                out[label] = [free[int(score[i].argmax())]]
    overall = sum(votes.values()) / max(1, sum(general_votes[g] for g in general_labels))
    look = []
    for label, covered in out.items():
        base = sum(general_votes[g] for g in covered)
        ratio = (votes[label] / base / overall) if base and overall else 0
        best = max(likeness(label, g) for g in covered)
        look.append((label, " + ".join(covered), round(best), round(ratio, 2), votes[label], base))
    return out, look


def area_name(ground: Ground, units: list[str]) -> tuple[str, list[dict]]:
    ordered = sorted(units, key=lambda u: (ground.unit[u][1] != "city", -ground.unit_people.get(u, 0), ground.unit[u][0]))
    members = [{"name": ground.unit[u][0], "kind": ground.unit[u][1]} for u in ordered]
    shown = [m["name"] if m["kind"] == "city" else f"{m['name']} Twp." for m in members]
    return (", ".join(shown) if len(shown) <= 4 else f"{', '.join(shown[:4])} + {len(shown) - 4} more"), members


def build(report: bool = False) -> dict:
    ground = Ground()
    general, primary = iowa_clarity.load("GENERAL"), iowa_clarity.load("PRIMARY")
    matches, sure = {}, {}
    for county, data in general.items():
        matches[county], sure[county] = match_general(ground, county, data)
    primary_labels, doubts, extra = {}, {}, []
    for county, data in primary.items():
        primary_labels[county], look = match_primary(ground, county, general[county], data, matches[county])
        doubts[county] = look
        for covered in primary_labels[county].values():
            extra.append([p for g in covered for p in matches[county][g]])
    groups = group_precincts(ground, general, matches, extra)

    members, pids = collections.defaultdict(list), collections.defaultdict(list)
    for item in list(groups.parent):
        (pids if item[0] == "p" else members)[groups.find(item)].append(item[1])
    county_of = {p: key(c) for p, c in zip(ground.precincts["pid"], ground.precincts["CoName"])}
    areas, area_of = [], {}
    for root, own in sorted(pids.items(), key=lambda kv: min(kv[1])):
        own = sorted(own)
        fips = ground.county_fips[county_of[own[0]]]
        if {ground.county_fips[county_of[p]] for p in own} != {fips}:
            raise ValueError(f"an area crosses a county line: {own}")
        if not members[root]:
            raise ValueError(f"precincts with no city or township: {own}")
        name, parts = area_name(ground, members[root])
        identity = f"{fips}P{int(own[0].split('-')[1]):04d}"
        areas.append({"id": identity, "county_fips": fips, "county_name": ground.county_name[fips], "name": name, "members": parts, "precincts": own,
                      "population": int(sum(ground.precinct_people.get(p, 0) for p in own))})
        area_of.update({p: identity for p in own})
    if len({a["id"] for a in areas}) != len(areas):
        raise ValueError("area ids collide")

    labels = {"GENERAL": {}, "PRIMARY": {}}
    for county, matched in matches.items():
        labels["GENERAL"][county] = {label: area_of[wanted[0]] for label, wanted in sorted(matched.items())}
        if set(labels["GENERAL"][county].values()) != {area_of[p] for p, c in county_of.items() if c == key(county)}:
            raise ValueError(f"{county}: an area has no general-election label")
    for county, covered in primary_labels.items():
        labels["PRIMARY"][county] = {}
        for label, generals in sorted(covered.items()):
            (area,) = {area_of[p] for g in generals for p in matches[county][g]}
            labels["PRIMARY"][county][label] = area

    if report:
        for county in sorted(matches):
            checks = [(label, matches[county][label]) for label, how in sure[county].items() if how == "check"]
            areas_touched = {area_of[p[0]] for _, p in checks}
            if len(areas_touched) > 1:
                print("general", county, "|", "; ".join(f"{label} -> {labels['GENERAL'][county][label][-5:]}" for label, _ in checks))
            odd = [row for row in doubts[county] if row[2] < 80 or not 0.55 < row[3] < 1.7]
            if odd:
                print("primary", county, "|", "; ".join(f"{a!r} <- {b!r} score {c} ratio {d} ({e}/{f})" for a, b, c, d, e, f in odd))
    return {"built_from": {"precincts": geo.SERVICE, "population": BLOCKS_URL, "results": iowa_clarity.BASE}, "areas": areas, "labels": labels, "unplaced": UNPLACED}


def write_population(areas: list[dict]) -> None:
    data = json.loads(POPULATION.read_text(encoding="utf-8"))
    data["states"]["19"] = {"year": 2020, "kind": "census_count", "source": "U.S. Census Bureau, 2020 Census block counts", "sourceUrl": BLOCKS_URL,
                            "units": {a["id"]: {"population": a["population"], "year": 2020, "kind": "census_count", "sourceUrl": BLOCKS_URL} for a in areas},
                            "geometryUnits": len(areas), "unmatchedGeometry": []}
    atomic_write_json(POPULATION, data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", action="store_true", help="print the matches worth a second look")
    args = parser.parse_args()
    result = build(args.report)
    geo.AREAS.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    write_population(result["areas"])
    sizes = collections.Counter(len(a["members"]) for a in result["areas"])
    print(f"{len(result['areas'])} areas from {sum(len(a['precincts']) for a in result['areas'])} precincts; single city or township: {sizes[1]}; largest holds {max(sizes)}")


if __name__ == "__main__":
    main()
