"""The 2026 mayoral elections of the cities among the 100 largest, one file each in ingestion/local_elections (owner, 2026-12-25). Los Angeles, St. Petersburg and Oklahoma City have builders of
their own (ingestion/build_*_mayor.py).

    python -m ingestion.build_city_mayors WORK [city ...]

WORK/<city>/ keeps what each city's election office and map server publish; a file missing there is downloaded once. Then `python -m ingestion.load_local_election FILE --apply` (on the server too).

Areas are council districts or wards where results can be added up to them exactly, otherwise precincts. Nothing is written unless the areas add up, candidate by candidate, to the official totals.

Parties: a label is given only where the references agree (Wikipedia's table of the 2026 elections in the 100 largest cities and the city's own article, with Ballotpedia where it was
seen). Where they disagree about somebody, or none names a party, none is shown and no hold or flip is claimed.
"""

import csv
import html
import io
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import geopandas
import openpyxl
import shapely

from ingestion.city_mayor_common import arcgis, assign, clarity, county_shapes, fetch, finish, grouped, land_inside, place_outline, shapes_by
from ingestion.local_place_geometry import residents

PT, CT, MT, ET = "America/Los_Angeles", "America/Chicago", "America/Phoenix", "America/New_York"
CA_CLOSE = {"close": "20:00", "close_note": "California's statutory poll-close time."}
TX_CLOSE = {"close": "19:00", "close_note": "Texas's statutory poll-close time."}
CLARITY = "https://results.enr.clarityelections.com/{}/reports/detailxml.zip"


def long_beach(work: Path):
    """Los Angeles County's "votes cast by council district" bulletin: the whole election was settled on 2 June (a majority in the first round)."""
    import fitz
    import pdfplumber
    path = fetch("https://content.lavote.gov/docs/rrcc/svc/4338_city_council_v3.pdf", work / "4338_city_council_v3.pdf")
    names = {"REX RICHARDSON": "Rex Richardson", "JOSHUA RODRIGUEZ": "Joshua Rodriguez", "CHRIS SWEENEY": "Chris Sweeney", "LEE GOLDIN": "Lee Goldin",
             "TERRI RIVERS": "Terri Rivers", "OSCAR CANCIO": "Oscar Cancio"}
    with fitz.open(path) as document:
        pages = [i + 1 for i in range(document.page_count) if re.search(r"CITY OF LONG BEACH\s+\d+(?:ST|ND|RD|TH) COUNCIL", document[i].get_text())]
    votes: dict[int, dict] = {}
    registered: dict[int, int] = {}
    with pdfplumber.open(path, pages=pages) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            district = int(re.search(r"CITY OF LONG BEACH\s+(\d+)(?:ST|ND|RD|TH) COUNCIL", text).group(1))
            found = re.search(r"\nREGISTRATION\s+([\d,]+)", text)
            if found:
                registered[district] = int(found.group(1).replace(",", ""))
            if "CITY OF LONG BEACH-MAYOR" in text:
                for printed, name in names.items():
                    for hit in re.finditer(re.escape(printed) + r"\s+([\d,]+)", text):
                        figure = int(hit.group(1).replace(",", ""))
                        if votes.setdefault(district, {}).setdefault(name, figure) != figure:
                            raise SystemExit(f"Long Beach district {district}: two figures for {name}")
            page.flush_cache()
    if sorted(votes) != list(range(1, 10)) or any(len(v) != len(names) for v in votes.values()):
        raise SystemExit(f"Long Beach: not every candidate was read in all nine districts ({ {d: len(v) for d, v in votes.items()} })")
    shapes = shapes_by(arcgis("https://services6.arcgis.com/yCArG7wGXGyWLqav/arcgis/rest/services/City_of_Long_Beach_Council_Districts/FeatureServer/0", work / "districts.geojson"),
                       lambda p: int(p["COUNCIL_NUMBER"]))
    areas = {d: {"name": f"District {d}", "geometry": shapes[d], "registered": registered.get(d)} for d in votes}
    official = {name: sum(v[name] for v in votes.values()) for name in names.values()}
    city = {
        "fips": "87", "geoid": "0643000", "counties": ["037"], "name": "Long Beach", "timezone": PT, **CA_CLOSE,
        "incumbents": ["Rex Richardson"], "parties": {"Rex Richardson": "DEM", "Joshua Rodriguez": "REP"},
        "providers": {"citywide": "Los Angeles County Registrar-Recorder (certified)", "district": "Los Angeles County Registrar-Recorder (certified, by council district)"},
        "registration": {"as_of": "2026-06-02", "note": "Registration at the 2 June 2026 election (county council-district bulletin)."},
        "sources": {"results": "Los Angeles County Registrar-Recorder, certified votes by council district",
                    "general": "https://content.lavote.gov/docs/rrcc/svc/4338_city_council_v3.pdf", "boundaries": "City of Long Beach, council districts"},
    }
    rounds = [{"type": "GENERAL", "date": "2026-06-02", "certified": "2026-06-26", "winner": "Rex Richardson", "advanced": [], "official": official, "areas": votes}]
    return city, rounds, areas


def clarity_by_district(work: Path, *, state_path, contest, names, precincts, districts, geoid, counties, label="District {}"):
    """One round from a county's Clarity precinct file, added up by council district. `precincts` and `districts` are {key: shape}; the district shapes are drawn cut to the city limits."""
    path = fetch(CLARITY.format(state_path), work / "detail.zip")
    votes, official, _ = clarity(path, contest, names)
    group = assign(votes, precincts, districts, people=lambda pieces: residents(work, geoid[:2], counties, pieces))
    limits = place_outline(work, geoid)
    areas = {d: {"name": label.format(d), "geometry": land_inside(shape, limits)} for d, shape in districts.items()}
    return grouped(votes, group), official, areas, path


def one_round(city: dict, date: str, certified: str, winner: str, official: dict, by_area: dict):
    return [{"type": "GENERAL", "date": date, "certified": certified, "winner": winner, "advanced": [], "official": official, "areas": by_area}]


def by_precinct(votes: dict, shapes: dict, extent, registered: dict | None = None) -> dict:
    """One area per precinct with votes, cut to `extent` (the city)."""
    missing = sorted(k for k in votes if k not in shapes)
    if missing:
        raise SystemExit(f"precincts with votes and no outline: {missing[:12]}")
    return {k: {"name": f"Precinct {k}", "geometry": land_inside(shapes[k], extent), "registered": (registered or {}).get(k)} for k in votes}


def arlington(work: Path):
    """By precinct: two county precincts have thousands of residents in two council districts, and the county reports whole precincts only, so districts cannot be added up."""
    precincts = shapes_by(arcgis("https://mapit.tarrantcounty.com/arcgis/rest/services/Elections/Voting_Precinct/MapServer/0", work / "precincts.geojson"), lambda p: str(p["Pct_Char"]).strip())
    districts = shapes_by(arcgis("https://services.arcgis.com/jXi5GuMZwfCYtZP9/arcgis/rest/services/TMW_Webmap_2026_WFL1/FeatureServer/1", work / "districts.geojson"),
                          lambda p: p["DISTRICTID"] if p["DISTRICTID"] in (1, 2, 3, 4, 5) else None)
    path = fetch(CLARITY.format("TX/Tarrant/126069/376509"), work / "detail.zip")
    votes, official, _ = clarity(path, "City of Arlington Mayor", {n: n for n in ("Jim Ross", "Steve Cavender", "Hunter Crow", "Shaun Mallory", "C. Phillip Dobson")})
    areas = by_precinct(votes, precincts, shapely.union_all(list(districts.values())))          # the five single-member districts together are the city
    city = {
        "fips": "75", "geoid": "4804000", "counties": ["439"], "name": "Arlington", "timezone": CT, **TX_CLOSE, "incumbents": ["Jim Ross"], "parties": {},
        "providers": {"citywide": "Tarrant County Elections (official)", "district": "Tarrant County Elections (official, by precinct)"},
        "sources": {"results": "Tarrant County Elections, official precinct results", "general": "https://results.enr.clarityelections.com/TX/Tarrant/126069/web.345435/",
                    "boundaries": "Tarrant County, voting precincts, cut to the City of Arlington's council districts"},
    }
    return city, one_round(city, "2026-05-02", "2026-05-13", "Jim Ross", official, votes), areas


def irving(work: Path):
    """Single-member districts 1 and 3-7: the county's own sub-precinct layer names each one's Irving district."""
    features = arcgis("https://services3.arcgis.com/zqe2kwz79KUqUvxC/arcgis/rest/services/Election_SubPrecincts_1638_20260707/FeatureServer/0", work / "precincts.geojson")
    features = [f for f in features if str(f["properties"].get("DIST07_CIT", "")).startswith("IR")]
    precincts = shapes_by(features, lambda p: str(p["COMBO1"]).strip())
    districts = shapes_by(features, lambda p: int(p["DIST07_CIT"][2:]))
    names = {"Al Zapanta": "Al Zapanta", "Zhanae Jackson": "Zhanae Jackson", "Olivia E. Novelo Abreu": "Olivia Novelo Abreu"}
    by_area, official, areas, _ = clarity_by_district(work, state_path="TX/Dallas/126268/371029", contest="Irving Mayor", names=names, precincts=precincts, districts=districts,
                                                     geoid="4837000", counties=["113"])
    city = {
        "fips": "84", "geoid": "4837000", "counties": ["113"], "name": "Irving", "timezone": CT, **TX_CLOSE, "incumbents": [],
        "parties": {"Zhanae Jackson": "DEM"},          # the references disagree about the winner's party, so none is shown for Zapanta and no hold or flip is claimed
        "providers": {"citywide": "Dallas County Elections (official)", "district": "Dallas County Elections (official, precincts added by council district)"},
        "sources": {"results": "Dallas County Elections, official precinct results", "general": "https://results.enr.clarityelections.com/TX/Dallas/126268/web.345435/",
                    "boundaries": "Dallas County Elections, sub-precincts with their Irving council district"},
    }
    return city, one_round(city, "2026-05-02", "2026-05-11", "Al Zapanta", official, by_area), areas


def lubbock(work: Path):
    precincts = shapes_by(arcgis("https://services8.arcgis.com/MIhGNssOLyVNizrA/arcgis/rest/services/Election_Layers/FeatureServer/2", work / "precincts.geojson"), lambda p: str(p["VoterPrecinct"]))
    districts = shapes_by(arcgis("https://services2.arcgis.com/eYXun6c1pgy8Qpta/arcgis/rest/services/Council_Districts/FeatureServer/0", work / "districts.geojson"), lambda p: int(p["DISTRICT"]))
    names = {n: n for n in ("Mark McBrayer", "Stephen J. Sanders", "Peggy Bohmfalk", "G. Todd Winans")}
    by_area, official, areas, _ = clarity_by_district(work, state_path="TX/Lubbock/126207/371826", contest="City of Lubbock Mayor", names=names, precincts=precincts,
                                                     districts=districts, geoid="4845000", counties=["303"])
    city = {
        "fips": "89", "geoid": "4845000", "counties": ["303"], "name": "Lubbock", "timezone": CT, **TX_CLOSE, "incumbents": ["Mark McBrayer"], "parties": {"Mark McBrayer": "REP"},
        "providers": {"citywide": "Lubbock County Elections (official)", "district": "Lubbock County Elections (official, precincts added by council district)"},
        "sources": {"results": "Lubbock County Elections, official precinct results", "general": "https://results.enr.clarityelections.com/TX/Lubbock/126207/web.345435/",
                    "boundaries": "City of Lubbock, council districts; Lubbock County, voting precincts"},
    }
    return city, one_round(city, "2026-05-02", "2026-05-13", "Mark McBrayer", official, by_area), areas


def newark(work: Path):
    """The county's precinct names begin with the ward ("Newark N-1" is in the North Ward), so the five wards add up exactly; registration is each ward's own precincts."""
    path = fetch(CLARITY.format("NJ/Essex/126285/372379"), work / "detail.zip")
    names = {"Ras J. BARAKA": "Ras Baraka", "Jhamar D. YOUNGBLOOD": "Jhamar Youngblood", "Debra L. SALTERS": "Debra Salters", "Sheila A. MONTAGUE": "Sheila Montague",
             "Tanisha H. GARNER": "Tanisha Garner", "Noble D. MILTON": "Noble Milton", "Douglas R. DAVIS": "Douglas Davis", "Nasheedah S. SINGLETON": "Nasheedah Singleton"}
    votes, official, registered = clarity(path, "Mayor - Newark", names)
    wards = {"C": "Central", "E": "East", "N": "North", "S": "South", "W": "West"}
    group = {precinct: wards[precinct.split()[-1].split("-")[0]] for precinct in votes}
    by_ward_registered = {}
    for precinct, count in registered.items():
        if precinct.startswith("Newark "):
            ward = wards[precinct.split()[-1].split("-")[0]]
            by_ward_registered[ward] = by_ward_registered.get(ward, 0) + count
    shapes = shapes_by(arcgis("https://services2.arcgis.com/XVOqAjTOJ5P6ngMu/arcgis/rest/services/Ward_Boundaries_for_New_Jersey/FeatureServer/0", work / "wards.geojson",
                              where="MUN_NAME='Newark City'"), lambda p: p["WARD_CODE"])
    limits = place_outline(work, "3451000")
    areas = {w: {"name": f"{w} Ward", "geometry": land_inside(shapes[w], limits), "registered": by_ward_registered.get(w)} for w in wards.values()}
    city = {
        "fips": "90", "geoid": "3451000", "counties": ["013"], "name": "Newark", "timezone": ET, "close": "20:00", "close_note": "Poll-close time for New Jersey's May municipal elections.",
        "incumbents": ["Ras Baraka"], "parties": {n: "DEM" for n in ("Ras Baraka", "Jhamar Youngblood", "Debra Salters", "Sheila Montague")} | {"Noble Milton": "REP"},
        "providers": {"citywide": "Essex County Clerk (official)", "district": "Essex County Clerk (official, election districts added by ward)"},
        "registration": {"as_of": "2026-05-12", "note": "Registration at the 12 May 2026 election (county precinct file)."},
        "sources": {"results": "Essex County, official election district results", "general": "https://results.enr.clarityelections.com/NJ/Essex/126285/web.345435/",
                    "boundaries": "NJ Office of GIS, ward boundaries"},
    }
    return city, one_round(city, "2026-05-12", "2026-05-20", "Ras Baraka", official, grouped(votes, group)), areas


def orange_county(work: Path, contest: str, names: dict):
    """Orange County's precinct results file: ({precinct: {name: votes}}, official totals, {precinct: registered voters}, {precinct: shape}). Rejected write-ins are not votes."""
    path = fetch("https://ocvote.gov/fileadmin/live/gen2026/media.zip", work / "media.zip")
    votes: dict = {}
    registered: dict = {}
    with zipfile.ZipFile(path) as archive, archive.open("results.txt") as raw:
        for row in csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"), delimiter="\t"):
            if row["Contest Title"] != contest or row["Choice Name1"].endswith("write-ins"):
                continue
            precinct = row[".Precinct"]
            if row["Precinct Reporting"] != "Reporting":
                raise SystemExit(f"{contest}: precinct {precinct} has not reported")
            name = names[row["Choice Name1"]]
            found = votes.setdefault(precinct, {})
            found[name] = found.get(name, 0) + int(row["Total Votes"])
            registered[precinct] = int(row["Registered Voters"])
    votes = {k: v for k, v in votes.items() if sum(v.values())}
    official = {name: sum(v.get(name, 0) for v in votes.values()) for name in names.values()}
    zipped = fetch("https://ocvote.gov/bin/maps/shapefiles/zip/Precincts_KMZ/OC_Precinct_2026_GE.zip", work / "precincts.zip")
    frame = geopandas.read_file(f"zip://{zipped.as_posix()}!OC_Precinct_2026_GE.shp").to_crs(4326)
    shapes = {str(row.Precinct): shapely.make_valid(row.geometry) for row in frame.itertuples()}
    return votes, official, registered, shapes


def orange_city(work: Path, *, fips, geoid, name, contest, names, layer, district_of, label, winner, incumbents, parties, map_source):
    votes, official, registered, precincts = orange_county(work, contest, names)
    districts = shapes_by(arcgis(layer, work / "districts.geojson"), district_of)
    pooled = votes.pop("99999", None)          # the county's one line for precincts too small to report on their own
    group = assign(votes, precincts, districts, people=lambda pieces: residents(work, "06", ["059"], pieces))
    limits = place_outline(work, geoid)
    by_district = {}
    for precinct in registered:
        if precinct in group:
            by_district[group[precinct]] = by_district.get(group[precinct], 0) + registered[precinct]
    areas = {d: {"name": label.format(d), "geometry": land_inside(shape, limits), "registered": by_district.get(d)} for d, shape in districts.items()}
    city = {
        "fips": fips, "geoid": geoid, "counties": ["059"], "name": name, "timezone": PT, **CA_CLOSE, "incumbents": incumbents, "parties": parties,
        "providers": {"citywide": "Orange County Registrar of Voters (certified)", "district": f"Orange County Registrar of Voters (certified, precincts added by council {label.split()[0].lower()})"},
        "registration": {"as_of": "2026-11-03", "note": "Registration at the 3 November 2026 election (county precinct results)."},
        "sources": {"results": "Orange County Registrar of Voters, certified precinct results", "general": "https://ocvote.gov/fileadmin/live/gen2026/media.zip", "boundaries": map_source},
    }
    rounds = one_round(city, "2026-11-03", "2026-12-01", winner, official, grouped(votes, group))
    if pooled:
        rounds[0]["unplaced"] = pooled
    return city, rounds, areas


def anaheim(work: Path):
    return orange_city(work, fips="73", geoid="0602000", name="Anaheim", contest="CITY OF ANAHEIM Mayor",
                       names={"ASHLEIGH AITKEN": "Ashleigh Aitken", "ALFREDO RODRIGUEZ": "Alfredo Rodriguez", "IMRAN SHARIEF": "Imran Sharief"},
                       layer="https://services2.arcgis.com/yrktbS5Xw87hJQvs/arcgis/rest/services/WebMap_Anaheim_AllLayers_WFL1/FeatureServer/1", district_of=lambda p: int(p["dist_num"]),
                       label="District {}", winner="Ashleigh Aitken", incumbents=["Ashleigh Aitken"], parties={"Ashleigh Aitken": "DEM"}, map_source="City of Anaheim, council districts")


def irvine(work: Path):
    return orange_city(work, fips="83", geoid="0636770", name="Irvine", contest="CITY OF IRVINE Mayor", names={"LARRY AGRAN": "Larry Agran", "MAKSIM V EGOROV": "Maksim Egorov"},
                       layer="https://services2.arcgis.com/3mkVbLdbLBFHrfbK/arcgis/rest/services/Irvine_Council_Districts/FeatureServer/0", district_of=lambda p: int(p["DISTRICT"]),
                       label="District {}", winner="Larry Agran", incumbents=["Larry Agran"], parties={"Larry Agran": "DEM"}, map_source="City of Irvine, council districts")


def santa_ana(work: Path):
    return orange_city(work, fips="99", geoid="0669000", name="Santa Ana", contest="CITY OF SANTA ANA Mayor",
                       names={"DAN SHIMELL": "Dan Shimell", "VALERIE AMEZCUA": "Valerie Amezcua", "DWAYNE SHIPP": "Dwayne Shipp"},
                       layer="https://gis.santa-ana.org/server/rest/services/Public/COC_CouncilWards/FeatureServer/0", district_of=lambda p: int(p["WARD_NO"]), label="Ward {}",
                       winner="Dan Shimell", incumbents=["Valerie Amezcua"], parties={"Dan Shimell": "DEM", "Valerie Amezcua": "DEM"}, map_source="City of Santa Ana, council wards")


def washoe_sheet(path: Path, contest: str):
    """Washoe County's "statement of votes cast" workbook: ({precinct: {name: votes} or None where hidden for privacy}, {precinct: registered}, official totals)."""
    book = openpyxl.load_workbook(path, read_only=True)
    votes: dict = {}
    registered: dict = {}
    official: dict = {}
    for sheet in book.worksheets:
        rows = list(sheet.iter_rows(values_only=True))
        if not any(r and str(r[0] or "").startswith(contest) for r in rows[:4]):
            continue
        header = next(r for r in rows if r and r[0] == "Precinct")
        columns = {}
        for i, cell in enumerate(header):
            if cell and "(NP)" in str(cell):
                last, first = str(cell).split("(NP)")[0].strip().split(", ", 1)
                columns[i] = f"{first} {last}"
        precinct = None
        for row in rows[rows.index(header) + 1:]:
            if not row or not row[0]:
                continue
            label = str(row[0])
            found = re.fullmatch(r".+ (\d{3,4})", label)
            if found and row[1] in ("", None):              # a heading, with a row for each way of voting under it and then "Total"
                precinct = found.group(1)
                continue
            total_of = found.group(1) if found else precinct if label == "Total" else None      # or one row per precinct
            if total_of:
                registered[total_of] = int(row[2])
                votes[total_of] = None if any(str(row[i]).startswith("*") for i in columns) else {n: int(row[i] or 0) for i, n in columns.items()}
                precinct = None
            elif label == "Washoe County - Total":
                official = {n: int(row[i]) for i, n in columns.items()}
    if not official:
        raise SystemExit(f"{path}: no county total for {contest}")
    return votes, registered, official


def reno(work: Path):
    """Six wards (the map the city drew for elections from 2024), added up from precincts; a few precincts' figures are hidden for voter privacy and stay in the city total only. Two rounds."""
    wards = shapes_by(arcgis("https://services5.arcgis.com/RjM4BJrv5ZkqP4XC/arcgis/rest/services/Final_Option_E/FeatureServer/1", work / "wards6.geojson"), lambda p: int(p["DISTRICT"]))
    precincts = shapes_by(arcgis("https://wcgisweb.washoecounty.us/arcgis/rest/services/ROV/ROV_Precincts_Work/MapServer/1", work / "precincts.geojson"), lambda p: str(p["PRECINCT"]))
    limits = place_outline(work, "3260600")
    rounds, registration = [], {}
    for kind, date, certified, url, filename in (
            ("PRIMARY", "2026-06-09", "2026-06-19", "https://www.washoecounty.gov/voters/results/datafiles/WASHOE2026PRIMARYSOVCFINAL.xlsx", "primary.xlsx"),
            ("GENERAL", "2026-11-03", "2026-11-13", "https://www.washoecounty.gov/voters/results/datafiles/StatementOfVotesCastRPTExcel.xlsx", "general.xlsx")):
        votes, registered, official = washoe_sheet(fetch(url, work / filename), "RENO CITY MAYOR")
        group = assign(registered, precincts, wards, people=lambda pieces: residents(work, "32", ["031"], pieces))
        by_ward = grouped({k: v for k, v in votes.items() if v}, group)
        leaders = sorted(official, key=official.get, reverse=True)
        spec = {"type": kind, "date": date, "certified": certified, "winner": leaders[0] if kind == "GENERAL" else None, "advanced": leaders[:2] if kind == "PRIMARY" else [],
                "official": official, "areas": by_ward}
        rounds.append(add_unplaced(spec))
        registration = {}
        for precinct, count in registered.items():
            registration[group[precinct]] = registration.get(group[precinct], 0) + count
    areas = {w: {"name": f"Ward {w}", "geometry": land_inside(shape, limits), "registered": registration.get(w)} for w, shape in wards.items()}
    city = {
        "fips": "98", "geoid": "3260600", "counties": ["031"], "name": "Reno", "timezone": PT, "close": "19:00", "close_note": "Nevada's statutory poll-close time.",
        "incumbents": [], "previous_party": "NP", "parties": {"Kate Marshall": "DEM", "Kathleen Taylor": "REP", 'George "Eddie" Lorton': "REP", 'Greg "Nutt" Nuttle': "DEM"},
        "providers": {"citywide": "Washoe County Registrar of Voters (certified)", "district": "Washoe County Registrar of Voters (certified, precincts added by ward)"},
        "registration": {"as_of": "2026-11-03", "note": "Registration at the 3 November 2026 election (county statement of votes cast)."},
        "sources": {"results": "Washoe County Registrar of Voters, statements of votes cast", "general": "https://www.washoecounty.gov/voters/results/datafiles/StatementOfVotesCastRPTExcel.xlsx",
                    "boundaries": "City of Reno, wards; Washoe County, precincts"},
    }
    return city, rounds, areas


def raleigh(work: Path):
    """North Carolina's precinct file reports early and absentee ballots by voting site, not precinct, so only the city's two county parts can be shown."""
    path = fetch("https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/results_pct_20261103.zip", work / "results.zip")
    by_county: dict = {"183": {}, "063": {}}
    codes = {"WAKE": "183", "DURHAM": "063"}
    with zipfile.ZipFile(path) as archive, archive.open(archive.namelist()[0]) as raw:
        for row in csv.DictReader(io.TextIOWrapper(raw, encoding="latin-1"), delimiter="\t"):
            if row["Contest Name"] != "CITY OF RALEIGH MAYOR":
                continue
            name = "Write-in" if "write-in" in row["Choice"].lower() else row["Choice"]
            found = by_county[codes[row["County"]]]
            found[name] = found.get(name, 0) + int(row["Total Votes"])
    official = {n: sum(v.get(n, 0) for v in by_county.values()) for n in {n for v in by_county.values() for n in v}}
    counties = county_shapes(work, "37", ["183", "063"])
    limits = place_outline(work, "3755000")
    areas = {code: {"name": name, "geometry": land_inside(counties[code], limits)} for code, name in (("183", "Wake County part"), ("063", "Durham County part"))}
    city = {
        "fips": "97", "geoid": "3755000", "counties": ["183", "063"], "name": "Raleigh", "timezone": ET, "close": "19:30", "close_note": "North Carolina's statutory poll-close time.",
        "incumbents": ["Janet Cowell"], "parties": {"Janet Cowell": "DEM", "Ashleigh Heath Armstrong": "IND"},
        "providers": {"citywide": "North Carolina State Board of Elections (certified)", "district": "North Carolina State Board of Elections (certified, by county)"},
        "sources": {"results": "North Carolina State Board of Elections, results by county", "general": "https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/results_pct_20261103.zip",
                    "boundaries": "U.S. Census Bureau, city limits and county lines"},
    }
    return city, one_round(city, "2026-11-03", "2026-11-24", "Janet Cowell", official, by_county), areas


SAN_DIEGO = "https://www.sdvote.com/content/dam/rov/en/archive/Statement%20of%20Votes%20Cast%20{}.zip"


def canvass_sheet(data, contest: str, names: dict, code_of):
    """One contest of a county "statement of votes cast" workbook (San Diego's and Alameda's share a layout): ({precinct: {name: votes}}, {precinct: registered},
    official totals). `code_of` gives a row's precinct number, or None for a mail-only precinct with no place on a map. A cell hidden for voter privacy is in the official totals only."""
    book = openpyxl.load_workbook(data, read_only=True)
    for sheet in book.worksheets[1:]:
        head = list(sheet.iter_rows(min_row=1, max_row=6, values_only=True))
        if len(head) < 6 or len(head[4]) < 3 or contest not in str(head[4][2]):
            continue
        columns = {i: names[cell] for i, cell in enumerate(head[5]) if cell in names}
        if len(columns) != len(names):
            raise SystemExit(f"{contest}: the sheet lists {[c for c in head[5] if c]}")
        votes, registered, official = {}, {}, {}
        for row in sheet.iter_rows(min_row=7, values_only=True):
            if not row or not row[0]:
                continue
            if row[0] == "Contest Total":
                official = {n: int(row[i]) for i, n in columns.items()}
            elif len(row) > 1 and row[1] == "Total":
                code = code_of(str(row[0]))
                if code is None:
                    continue
                registered[code] = registered.get(code, 0) + int(row[2])
                if not any(str(row[i]).startswith("*") for i in columns):
                    votes[code] = {n: int(row[i] or 0) for i, n in columns.items()}
        return votes, registered, official
    raise SystemExit(f"no sheet for {contest}")


def san_diego_sheet(work: Path, month: str, contest: str, names: dict):
    path = fetch(SAN_DIEGO.format(month), work / f"sovc{month}.zip")
    with zipfile.ZipFile(path) as archive:
        member = next(n for n in archive.namelist() if n.endswith(".xlsx") and "Batch" not in n)
        data = io.BytesIO(archive.read(member))
    return canvass_sheet(data, contest, names, lambda label: None if label.endswith("VBM-AV") else label.split("-")[1])


def add_unplaced(spec: dict) -> dict:
    """Records what the official totals hold and no area does (figures a county hides for privacy)."""
    missing = {n: total - sum(v.get(n, 0) for v in spec["areas"].values()) for n, total in spec["official"].items()}
    if any(missing.values()):
        spec["unplaced"] = missing
    return spec


def oakland(work: Path):
    """Seven council districts, added up from the precincts of the 3 November election. Ranked choice: the figures are first choices, and the winner had a majority of them."""
    path = fetch("https://acvote.alamedacountyca.gov/acvote-assets/02_election_information/PDFs/20261103/Results/"
                 "Statement%20of%20Vote%20-%20November%203,%202026%20General%20Election.xlsx", work / "sov.xlsx")
    votes, registered, official = canvass_sheet(path, "Mayor - Oakland", {"BARBARA LEE": "Barbara Lee", "JULIUS ROBINSON": "Julius Robinson",
                                                                          "BRENDA F. GRISHAM": "Brenda Grisham", "MINDY RUTH PECHENUK": "Mindy Pechenuk"}, lambda label: label)
    precincts = shapes_by(arcgis("https://services5.arcgis.com/ROBnTHSNjoZ2Wm1P/arcgis/rest/services/Consolidated_Precincts_20261103/FeatureServer/0", work / "precincts.geojson"),
                          lambda p: str(p["Precinct_ID"]))
    districts = shapes_by(arcgis("https://services.arcgis.com/9tC74aDHuml0x5Yz/arcgis/rest/services/CouncilDistrict_2022_Revised/FeatureServer/0", work / "districts.geojson"),
                          lambda p: int(p["NAME"]))
    present = {code: {"": count} for code, count in registered.items() if count}
    group = assign(present, precincts, districts, people=lambda pieces: residents(work, "06", ["001"], pieces))
    by_district = grouped({k: v for k, v in votes.items() if k in group}, group)
    registration: dict = {}
    for code, count in registered.items():
        if code in group:
            registration[group[code]] = registration.get(group[code], 0) + count
    limits = place_outline(work, "0653000")
    areas = {d: {"name": f"District {d}", "geometry": land_inside(shape, limits), "registered": registration.get(d)} for d, shape in districts.items()}
    city = {
        "fips": "95", "geoid": "0653000", "counties": ["001"], "name": "Oakland", "timezone": PT, **CA_CLOSE, "incumbents": ["Barbara Lee"], "parties": {"Barbara Lee": "DEM"},
        "providers": {"citywide": "Alameda County Registrar of Voters (certified, first choices)", "district": "Alameda County Registrar of Voters (certified, first choices by council district)"},
        "registration": {"as_of": "2026-11-03", "note": "Registration at the 3 November 2026 election (county statement of the vote)."},
        "sources": {"results": "Alameda County Registrar of Voters, certified statement of the vote (ranked-choice contest, first choices)", "general": str(
            "https://acvote.alamedacountyca.gov/election-information"), "boundaries": "City of Oakland, council districts; Alameda County, precincts"},
    }
    return city, [add_unplaced({"type": "GENERAL", "date": "2026-11-03", "certified": "2026-12-01", "winner": "Barbara Lee", "advanced": [], "official": official, "areas": by_district})], areas


def chula_vista(work: Path):
    """Four council districts: the county's home-precinct map names each precinct's district, for June and November alike."""
    features = arcgis("https://geo.sandag.org/server/rest/services/Hosted/Voter_Home_Precinct_2026_03_05/FeatureServer/0", work / "home_precincts.geojson")
    features = [f for f in features if "CHULA VISTA CITY COUNCIL" in str(f["properties"]["ctycc"])]
    district_of = {str(f["properties"]["precinct"]): int(str(f["properties"]["ctycc"]).split()[-1]) for f in features}
    districts = shapes_by(features, lambda p: int(str(p["ctycc"]).split()[-1]))
    limits = place_outline(work, "0613392")
    rounds, registration = [], {}
    names = {"JOHN MCCANN": "John McCann", "FRANCISCO TAMAYO": "Francisco Tamayo"}
    for kind, date, certified, month, said in (("PRIMARY", "2026-06-02", "2026-07-07", "202606", names | {"YAIR GERSTEN": "Yair Gersten"}),
                                              ("GENERAL", "2026-11-03", "2026-12-04", "202611", names)):
        votes, registered, official = san_diego_sheet(work, month, "CITY OF CHULA VISTA MAYOR", said)
        by_district = grouped(votes, district_of)
        leaders = sorted(official, key=official.get, reverse=True)
        spec = {"type": kind, "date": date, "certified": certified, "winner": leaders[0] if kind == "GENERAL" else None, "advanced": leaders[:2] if kind == "PRIMARY" else [],
                "official": official, "areas": by_district}
        rounds.append(add_unplaced(spec))
        registration = {}
        for code, count in registered.items():
            registration[district_of[code]] = registration.get(district_of[code], 0) + count
    areas = {d: {"name": f"District {d}", "geometry": land_inside(shape, limits), "registered": registration.get(d)} for d, shape in districts.items()}
    city = {
        "fips": "80", "geoid": "0613392", "counties": ["073"], "name": "Chula Vista", "timezone": PT, **CA_CLOSE, "incumbents": ["John McCann"],
        "parties": {"John McCann": "REP", "Francisco Tamayo": "DEM"},
        "providers": {"citywide": "San Diego County Registrar of Voters (certified)", "district": "San Diego County Registrar of Voters (certified, precincts added by council district)"},
        "registration": {"as_of": "2026-11-03", "note": "Registration at the 3 November 2026 election (county statement of votes cast)."},
        "sources": {"results": "San Diego County Registrar of Voters, official statements of votes cast", "general": SAN_DIEGO.format("202611"),
                    "boundaries": "San Diego County, home precincts with their council district"},
    }
    return city, rounds, areas


CLARK_CVR = {"PRIMARY": ("primary", "https://elections.clarkcountynv.gov/electionresultsTV/cvr/26PE/26PE_CC_CVR_Export_JUN_Final_Confidential.zip"),
             "GENERAL": ("general", "https://elections.clarkcountynv.gov/electionresultsTV/cvr/26GE/26GE_CC_CVR_Export_NOV_Final_Confidential.zip")}


def clark_tally(shared: Path, kind: str) -> dict:
    """Clark County publishes its results below the county only as one row per ballot. They are added up once, {contest: {precinct: {name: votes}}} for the mayor
    contests, and kept beside the download. A vote the county blanked for privacy ("*") is in its official totals only."""
    stem, url = CLARK_CVR[kind]
    saved = shared / f"{stem}.json"
    if not saved.exists():
        archive = zipfile.ZipFile(fetch(url, shared / f"{stem}.zip"))
        rows = csv.reader(io.TextIOWrapper(archive.open(archive.namelist()[0]), encoding="utf-8-sig"))
        title, contests, names, header = next(rows), next(rows), next(rows), next(rows)
        columns = [(i, c.split(" - ")[0], names[i]) for i, c in enumerate(contests) if "MAYOR" in c.upper() and ("HENDERSON" in c or "NORTH LAS VEGAS" in c)]
        where = header.index("PrecinctPortion")
        found: dict = {}
        ballots = 0
        for row in rows:
            ballots += 1
            for i, contest, name in columns:
                value = row[i].strip('="')
                if value in ("", "*"):
                    continue
                precinct = row[where].strip('="').split()[0].split(".")[0]
                votes = found.setdefault(contest, {}).setdefault(precinct, {})
                votes[name] = votes.get(name, 0) + int(value)
        saved.write_text(json.dumps({"ballots": ballots, "title": title[0], "contests": found}), encoding="utf-8")
    return json.loads(saved.read_text(encoding="utf-8"))["contests"]


def clark_city(work: Path, *, fips, geoid, name, contest, official, parties, incumbents, winner, previous_party=None):
    """Four council wards; the county's precinct map names each precinct's ward. `official` is {round: {name as printed: votes}} from the county's results pages."""
    features = arcgis("https://maps.clarkcountynv.gov/arcgis/rest/services/Elections/gismo_GISMO_precinct_p/MapServer/0", work / "precincts.geojson")
    ward_of = {str(f["properties"]["PREC"]): int(f["properties"]["WARD"]) for f in features}
    shapes = shapes_by(features, lambda p: str(p["PREC"]))
    person = lambda printed: " ".join(reversed(printed.split(", ", 1)))
    rounds, inside = [], set()
    for kind, date, certified in (("PRIMARY", "2026-06-09", "2026-06-18"), ("GENERAL", "2026-11-03", "2026-11-13")):
        tally = clark_tally(work.parent / "clark_shared", kind)
        precincts = next(v for k, v in tally.items() if k.startswith(contest))
        inside |= set(precincts)
        votes = {p: {person(n): v for n, v in found.items()} for p, found in precincts.items()}
        totals = {person(n): v for n, v in official[kind].items()}
        leaders = sorted(totals, key=totals.get, reverse=True)
        rounds.append(add_unplaced({"type": kind, "date": date, "certified": certified, "winner": winner if kind == "GENERAL" else None,
                                    "advanced": leaders[:2] if kind == "PRIMARY" else [], "official": totals, "areas": grouped(votes, ward_of)}))
    limits = place_outline(work, geoid)
    wards = {w: shapely.union_all([shapes[p] for p in inside if ward_of[p] == w]) for w in sorted({ward_of[p] for p in inside})}
    areas = {w: {"name": f"Ward {w}", "geometry": land_inside(shape, limits)} for w, shape in wards.items()}
    city = {
        "fips": fips, "geoid": geoid, "counties": ["003"], "name": name, "timezone": PT, "close": "19:00", "close_note": "Nevada's statutory poll-close time.",
        "incumbents": incumbents, "parties": parties, **({"previous_party": previous_party} if previous_party else {}),
        "providers": {"citywide": "Clark County Election Department (official)", "district": "Clark County Election Department (official ballot export, added by ward)"},
        "sources": {"results": "Clark County Election Department, certified totals and ballot-level export", "general": "https://elections.clarkcountynv.gov/electionresultsTV/results.aspx",
                    "boundaries": "Clark County, voting precincts with their ward"},
    }
    return city, rounds, areas


def henderson(work: Path):
    return clark_city(work, fips="82", geoid="3231900", name="Henderson", contest="CITY OF HENDERSON MAYOR", winner="Michelle Romero", incumbents=["Michelle Romero"],
                      parties={"Michelle Romero": "REP"},
                      official={"PRIMARY": {"Chadwick, Hollie": 13432, "Price, Adam": 12504, 'Ramirez, Andrew "Your Boy Rue"': 1847, "Romero, Michelle": 29040, "Scorsetti, Angeles": 1549},
                                "GENERAL": {"Chadwick, Hollie": 45244, "Romero, Michelle": 69703}})


def north_las_vegas(work: Path):
    return clark_city(work, fips="94", geoid="3251800", name="North Las Vegas", contest="CITY OF NORTH LAS VEGAS MAYOR", winner="Daniele Monroe-Moreno", incumbents=[],
                      previous_party="DEM", parties={"Daniele Monroe-Moreno": "DEM", "Scott Black": "DEM"},
                      official={"PRIMARY": {"Black, Scott": 12198, "Bouchard, Gary": 925, "Langdon, Zaire": 1007, "Monroe-Moreno, Daniele": 13809, "Thorns, Henry": 1405},
                                "GENERAL": {"Black, Scott": 29946, "Monroe-Moreno, Daniele": 42278}})


def pdf_text(path: Path, *options: str) -> str:
    """The text of a PDF in the order it was written (poppler's pdftotext)."""
    program = shutil.which("pdftotext")
    if program is None:
        raise SystemExit("pdftotext (poppler) is needed to read this report")
    return subprocess.run([program, "-raw", "-enc", "UTF-8", *options, str(path), "-"], capture_output=True, check=True).stdout.decode("utf-8").replace("\r\n", "\n")


def fayette_report(path: Path) -> dict:
    """Fayette County's candidate precinct report: {precinct: (council district or None, {mayor candidate as printed: total votes})}. All twelve council seats are on
    every November ballot, so each precinct's own page names its district; in May only the contested seats appear."""
    head = re.compile(r"^([A-Z]\d{3})-.+?\s+[\d,]+ ballots cast$")
    pages: dict = {}
    current = None
    for line in pdf_text(path).splitlines():
        line = line.strip("\f").strip()
        found = head.match(line)
        if found:
            current = found.group(1)
        elif current:
            pages.setdefault(current, []).append(line)
    out = {}
    for precinct, lines in pages.items():
        districts = {int(d) for line in lines for d in re.findall(r"URBAN COUNTY COUNCIL District (\d{1,2}) ", line)}
        start = next(i for i, line in enumerate(lines) if line.startswith("MAYOR - (Vote for"))
        body = []
        for line in lines[start + 1:]:
            if line.startswith("Cast Votes:"):
                break
            body.append(line)
        table = " ".join(body).split(" Total ", 1)[-1]
        votes = {}
        for name, figures in re.findall(r"(.+?)((?:\s+[\d,]+\s+\d+\.\d+%){3,6})", table):        # by way of voting, the total last
            name = re.sub(r"\s+(REP|DEM|IND|KY|LIB|NP)$", "", name.strip())
            votes[name] = int(re.findall(r"([\d,]+)\s+\d+\.\d+%", figures)[-1].replace(",", ""))
        if len(districts) > 1 or not votes:
            raise SystemExit(f"precinct {precinct}: districts {districts}, mayor {votes}")
        out[precinct] = (districts.pop() if districts else None, votes)
    return out


def lexington(work: Path):
    """Twelve council districts, added up from the precinct reports of May and November."""
    base = "https://dt4647cgvo9o2.cloudfront.net/wp-content/uploads/2026/"
    names = {"Linda GORTON": "Linda Gorton", "Raquel E. CARTER": "Raquel Carter", "Greg O'NEAL": "Greg O'Neal", "C. E. HUFFMAN": "C. E. Huffman",
             "Darnell TAGALOA": "Darnell Tagaloa", "Skip HORINE": "Skip Horine", "Ramazani ASMANI": "Ramazani Asmani"}
    rounds, district_of = [], {}
    for kind, date, certified, url, filename in (
            ("GENERAL", "2026-11-03", "2026-11-13", base + "11/13124054/Official-Candidate-Precinct-Report-11-10-2026-03-04-33-PM.pdf", "general.pdf"),
            ("PRIMARY", "2026-05-19", "2026-06-23", base + "06/23091633/Fayette-Co-Official-Precinct-P26.pdf", "primary.pdf")):
        report = fayette_report(fetch(url, work / filename))
        if kind == "GENERAL":
            district_of = {precinct: district for precinct, (district, _) in report.items()}
        wrong = sorted(p for p, (district, _) in report.items() if district_of.get(p) is None or district not in (None, district_of[p]))
        if wrong:
            raise SystemExit(f"Lexington {kind}: precincts with no settled district: {wrong[:12]}")
        by_district: dict = {}
        for precinct, (_, votes) in report.items():
            into = by_district.setdefault(district_of[precinct], {})
            for printed, count in votes.items():
                into[names[printed]] = into.get(names[printed], 0) + count
        official = {n: sum(v.get(n, 0) for v in by_district.values()) for n in next(iter(by_district.values()))}
        leaders = sorted(official, key=official.get, reverse=True)
        rounds.insert(0, {"type": kind, "date": date, "certified": certified, "winner": leaders[0] if kind == "GENERAL" else None,
                          "advanced": leaders[:2] if kind == "PRIMARY" else [], "official": official, "areas": by_district})
    districts = shapes_by(arcgis("https://services1.arcgis.com/Mg7DLdfYcSWIaDnu/arcgis/rest/services/Council_District/FeatureServer/0", work / "districts.geojson"),
                          lambda p: int(p["DISTRICT"]))
    limits = place_outline(work, "2146027")
    areas = {d: {"name": f"District {d}", "geometry": land_inside(shape, limits)} for d, shape in districts.items()}
    city = {
        "fips": "86", "geoid": "2146027", "counties": ["067"], "name": "Lexington", "timezone": ET, "close": "18:00", "close_note": "Kentucky's statutory poll-close time.",
        "incumbents": ["Linda Gorton"], "parties": {"Linda Gorton": "REP", "Raquel Carter": "DEM"},
        "providers": {"citywide": "Fayette County Clerk (official)", "district": "Fayette County Clerk (official, precincts added by council district)"},
        "sources": {"results": "Fayette County Clerk, official precinct reports", "general": "https://fayettekyclerk.gov/elections/election-results/",
                    "boundaries": "Lexington-Fayette Urban County Government, council districts"},
    }
    return city, rounds, areas


def st_lucie_report(path: Path, contest: str, candidates: list[str]):
    """St. Lucie County's "statement of votes cast": ({precinct: {name: votes}}, {precinct: registered}, official totals). `candidates` in the order of the columns."""
    lines = [line.strip("\f").strip() for line in pdf_text(path).splitlines()]
    number = lambda s: int(s.replace(",", ""))
    registered: dict = {}
    votes: dict = {}
    official: dict = {}
    for line in lines:
        if "(Vote for" in line:                                   # the registration pages come before the first contest
            break
        found = re.fullmatch(r"Precinct (\d+) ([\d,]+) ([\d,]+)", line)
        if found:
            registered[found.group(1)] = number(found.group(2))
    inside = reading = False
    header: list = []
    for line in lines:
        if "(Vote for" in line:
            inside = line.startswith(contest)
            reading = False
            continue
        if not inside:
            continue
        if line == "Precinct":
            header, reading = [], False
        elif line == "Total Votes":
            if header != candidates:
                raise SystemExit(f"{contest}: the report's columns are {header}")
            reading = True
        elif not reading:
            header.append(line)
        else:
            found = re.fullmatch(r"(?:Precinct (\d+)|St\. Lucie County - Total) ([\d, ]+)", line)
            if not found:
                continue
            figures = [number(f) for f in found.group(2).split()]
            if len(figures) != len(candidates) + 1 or sum(figures[:-1]) != figures[-1]:
                raise SystemExit(f"{contest}: {line!r} does not add up")
            row = dict(zip(candidates, figures))
            if found.group(1):
                votes[found.group(1)] = row
            else:
                official = row
    if not official:
        raise SystemExit(f"{contest}: no total found")
    return {k: v for k, v in votes.items() if sum(v.values())}, registered, official


def port_st_lucie(work: Path):
    """By precinct: the county reports whole precincts, and several have residents in two council districts. The county's own map layer predates precinct 92, so the outlines are the
    ones in the precinct map the Supervisor of Elections links to from its maps page. Registration is not used: a precinct partly outside the city counts voters who had no vote here."""
    page = "https://www.stlucievotes.gov/Documents/Public%20Records/Election%20Results/2020%20to%202029/2026/"
    general = fetch(page + "General/November%2003,%202026_StatementOfVotesCast.pdf", work / "general.pdf")
    primary = fetch(page + "Primary/August%2018,%202026_StatementOfVotesCast.pdf", work / "primary.pdf")
    outlines = fetch("https://votestlucie.dolphmap.com/clients/votestlucie/assets/precincts.geojson", work / "precincts2026.geojson")
    precincts = shapes_by(json.loads(outlines.read_text(encoding="utf-8"))["features"], lambda p: str(p["PRECINCT"]))
    contest = "City of Port St. Lucie Mayor"
    last, _, last_official = st_lucie_report(general, contest, ["Steven Giordano", "Shannon M. Martin"])
    first, _, first_official = st_lucie_report(primary, contest, ["Steven Giordano", "Shannon M. Martin", "Eric Strazzeri"])
    renamed = lambda row: {("Shannon Martin" if n == "Shannon M. Martin" else n): v for n, v in row.items()}
    last, first = {k: renamed(v) for k, v in last.items()}, {k: renamed(v) for k, v in first.items()}
    areas = by_precinct({**first, **last}, precincts, place_outline(work, "1258715"))
    city = {
        "fips": "96", "geoid": "1258715", "counties": ["111"], "name": "Port St. Lucie", "timezone": ET, "close": "19:00", "close_note": "Florida's statutory poll-close time.",
        "incumbents": ["Shannon Martin"], "parties": {},                 # a nonpartisan office; no party is claimed for anyone
        "providers": {"citywide": "St. Lucie County Supervisor of Elections (official)", "district": "St. Lucie County Supervisor of Elections (official, by precinct)"},
        "sources": {"results": "St. Lucie County Supervisor of Elections, statements of votes cast", "general": page + "General/November%2003,%202026_StatementOfVotesCast.pdf",
                    "boundaries": "St. Lucie County Supervisor of Elections, precinct map, cut to the city limits"},
    }
    rounds = [
        {"type": "PRIMARY", "date": "2026-08-18", "certified": "2026-09-24", "winner": None, "advanced": ["Shannon Martin", "Steven Giordano"], "official": renamed(first_official), "areas": first},
        {"type": "GENERAL", "date": "2026-11-03", "certified": "2026-11-16", "winner": "Steven Giordano", "advanced": [], "official": renamed(last_official), "areas": last},
    ]
    return city, rounds, areas


def lee_report(work: Path, event: str, stage: str, contest: str):
    """Lee County's two exports for one election: ({precinct: {name: votes}}, official totals from the summary export, the date the exports were made)."""
    listing = fetch(f"https://enr.electionsfl.org/LEE/{event}/Reports/", work / f"{stage}_reports.html").read_text(encoding="utf-8", errors="replace")
    found = {}
    for kind in ("CandidateResultsbyPrecinctandParty", "CandidateSummaryResultsbyParty"):
        url = re.search(r'https://s3[^"\']+' + kind + r'_(\d{4}-\d{2}-\d{2})[^"\']+\.csv', listing)
        path = fetch(url.group(0), work / f"{stage}_{kind}.csv")
        with path.open(encoding="utf-8-sig", newline="") as handle:
            found[kind] = [row for row in csv.DictReader(handle) if row["Contest"] == contest]
        made = url.group(1)
    votes: dict = {}
    for row in found["CandidateResultsbyPrecinctandParty"]:
        into = votes.setdefault(row["Precinct Name"], {})
        into[row["Candidate Issue"]] = into.get(row["Candidate Issue"], 0) + int(row["Total Votes"])
    official: dict = {}
    for row in found["CandidateSummaryResultsbyParty"]:
        official[row["Candidate Issue"]] = official.get(row["Candidate Issue"], 0) + int(row["Total Votes"])
    return {k: v for k, v in votes.items() if sum(v.values())}, official, made


def cape_coral(work: Path):
    """By precinct: council members are elected by the whole city, so no contest says which district a precinct is in, and the city's district map needs a login."""
    outlines = fetch("https://leevote.dolphmap.com/clients/leevote/assets/precincts.geojson", work / "precincts.geojson")
    precincts = shapes_by(json.loads(outlines.read_text(encoding="utf-8"))["features"], lambda p: str(p["PRECINCT"]))
    first, first_official, first_made = lee_report(work, "4025", "primary", "City of Cape Coral Mayor")
    last, last_official, last_made = lee_report(work, "4111", "general", "City of Cape Coral Mayor")
    areas = by_precinct({**first, **last}, precincts, place_outline(work, "1210275"))
    city = {
        "fips": "76", "geoid": "1210275", "counties": ["071"], "name": "Cape Coral", "timezone": ET, "close": "19:00", "close_note": "Florida's statutory poll-close time.",
        "incumbents": ["John Gunter"], "parties": {},                    # a nonpartisan office
        "providers": {"citywide": "Lee County Supervisor of Elections (official)", "district": "Lee County Supervisor of Elections (official, by precinct)"},
        "sources": {"results": "Lee County Supervisor of Elections, results by precinct", "general": "https://enr.electionsfl.org/LEE/4111/Reports/",
                    "boundaries": "Lee County Supervisor of Elections, precinct map, cut to the city limits"},
    }
    rounds = [
        {"type": "PRIMARY", "date": "2026-08-18", "certified": first_made, "winner": None, "advanced": ["Rick Erickson", "Lisa Cohen-Adkinson"], "official": first_official, "areas": first},
        {"type": "GENERAL", "date": "2026-11-03", "certified": last_made, "winner": "Rick Erickson", "advanced": [], "official": last_official, "areas": last},
    ]
    return city, rounds, areas


def frisco(work: Path):
    """Two counties. Collin reports by precinct; Denton's site admits no scripts, so its part of the city is one area: the city's canvass less Collin County's own totals (which the
    canvass's split of ballots between the counties agrees with exactly)."""
    archive = "https://www.collincountytx.gov"
    listing = fetch(archive + "/Elections/election-results-archive", work / "archive.html").read_text(encoding="utf-8", errors="replace")

    def collin_file(key: str, name: str) -> Path:
        href = next(h for h in re.findall(r'href="([^"]+)"', listing) if key in h)
        return fetch(archive + html.unescape(href).replace(" ", "%20"), work / name)

    workbook = collin_file("may-2-2026---joint-election---precinct-export", "may.xlsx")
    may_summary = collin_file("may-2-2026---joint-election---summary-report", "may_summary.pdf")
    june_report = collin_file("june-13-2026---joint-runoff-election---official-final-precinct-report.pdf", "june_collin.pdf")
    june_summary = collin_file("june-13-2026---joint-runoff-election---official-final-summary-report", "june_summary.pdf")
    city_page = "https://www.friscotexas.gov/DocumentCenter/View/"
    may_canvass = fetch(city_page + "42184/May-2-2026-General-Election-Final-Results-Canvass_12-May-2026", work / "canvass_general.pdf")
    june_canvass = fetch(city_page + "42403/June-13-2026-Runoff-Election-Final-Canvass-Results_23-June-2026", work / "canvass_runoff.pdf")
    number = lambda s: int(s.replace(",", ""))
    title = r"Mayor \S{1,3} City of Frisco"                             # the county writes a hyphen in one report and a dash in another

    def figures(text: str, names: list[str]) -> dict:
        out = {}
        for name in names:
            found = re.search(r"^" + name + r"(?: Runoff)? (.+)$", text, re.M)
            out[name] = found.group(1).split()
        return out

    def canvass(path: Path, names: list[str]) -> dict:
        text = pdf_text(path)
        block = text[text.index("MAYOR/"):text.index("TOTAL VOTES", text.index("MAYOR/"))]
        return {n: number(f[-2]) for n, f in figures(block, names).items()}           # ... total, percentage

    def summary(path: Path, names: list[str]) -> dict:
        text = pdf_text(path)
        block = text[re.search(title, text).start():]
        return {n: number(f[0]) for n, f in figures(block[:block.index("Total Votes Cast")], names).items()}

    first_names = ["John Keating", "Shona Sowell", "Rod Vilhauer", "Mark Hill"]
    last_names = ["Rod Vilhauer", "Mark Hill"]
    sheet = openpyxl.load_workbook(workbook, read_only=True).worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    columns = {rows[2][i]: i for i, title in enumerate(rows[0]) if title and str(title).startswith("Mayor") and str(title).endswith("City of Frisco") and rows[2][i] in first_names}
    if sorted(columns) != sorted(first_names):
        raise SystemExit(f"Frisco: the county workbook's columns are {sorted(columns)}")
    first = {}
    for row in rows[3:]:
        found = re.fullmatch(r"Precinct 0*(\d+)", str(row[2]))                          # the last row is the county's total
        if found and any(row[i] for i in columns.values()):
            first[found.group(1)] = {name: int(row[i] or 0) for name, i in columns.items()}
    last = {}
    blocks = re.split(r"\nPrecinct (\d+)\n", pdf_text(june_report))
    for precinct, block in zip(blocks[1::2], blocks[2::2]):
        if re.search(title, block):
            block = block[re.search(title, block).start():]
            votes = {n: number(f[0]) for n, f in figures(block[:block.index("Total Votes Cast")], last_names).items()}
            into = last.setdefault(precinct.lstrip("0"), dict.fromkeys(last_names, 0))
            for name, count in votes.items():
                into[name] += count

    rounds = []
    for kind, date, certified, winner, advanced, names, by_precinct_votes, county_file, city_file in (
            ("PRIMARY", "2026-05-02", "2026-05-12", None, ["Mark Hill", "Rod Vilhauer"], first_names, first, may_summary, may_canvass),
            ("GENERAL", "2026-06-13", "2026-06-23", "Mark Hill", [], last_names, last, june_summary, june_canvass)):
        collin, citywide = summary(county_file, names), canvass(city_file, names)
        denton = {n: citywide[n] - collin[n] for n in names}
        unplaced = {n: collin[n] - sum(v[n] for v in by_precinct_votes.values()) for n in names}
        if min(denton.values()) < 0 or min(unplaced.values()) < 0:
            raise SystemExit(f"Frisco {kind}: the county and city figures do not agree ({denton} {unplaced})")
        rounds.append({"type": kind, "date": date, "certified": certified, "winner": winner, "advanced": advanced, "official": citywide,
                       "areas": {**by_precinct_votes, "denton": denton}, "unplaced": {n: v for n, v in unplaced.items() if v}})

    shapes = shapes_by(arcgis("https://maps.collincountytx.gov/server/rest/services/InteractiveMap/Election_Department/MapServer/0", work / "precincts.geojson"),
                       lambda p: str(p["PRECINCT"]))
    limits = place_outline(work, "4827684")
    counties = county_shapes(work, "48", ["085", "121"])
    areas = by_precinct({**first, **last}, shapes, land_inside(limits, counties["085"]))
    areas["denton"] = {"name": "Denton County part", "geometry": land_inside(limits, counties["121"]), "registered": None}
    city = {
        "fips": "81", "geoid": "4827684", "counties": ["085", "121"], "name": "Frisco", "timezone": CT, **TX_CLOSE, "incumbents": [], "parties": {},
        "providers": {"citywide": "City of Frisco canvass (official)", "district": "Collin County Elections (official, by precinct); Denton County part: city canvass less Collin County"},
        "sources": {"results": "City of Frisco final canvass; Collin County Elections precinct reports", "general": city_page + "42403/",
                    "boundaries": "Collin County voting precincts and Census county lines, cut to the city limits"},
    }
    return city, rounds, areas


def typed_table(name: str) -> tuple[dict, dict]:
    """A table transcribed from a scanned report (ingestion/city_mayor_tables): ({precinct: {name: votes}}, the report's own Totals line).
    Every row has to add up to its own total and every column to the Totals line, or nothing is built."""
    with (Path(__file__).resolve().parent / "city_mayor_tables" / name).open(encoding="utf-8", newline="") as handle:
        header, *rows = list(csv.reader(handle))
    names = header[1:-1]
    table = {row[0]: dict(zip(names, map(int, row[1:-1]))) for row in rows[:-1]}
    totals = dict(zip(names, map(int, rows[-1][1:-1])))
    wrong = [row[0] for row in rows if sum(map(int, row[1:-1])) != int(row[-1])]
    wrong += [n for n in names if sum(v[n] for v in table.values()) != totals[n]]
    if wrong or len(table) != len(rows) - 1:
        raise SystemExit(f"{name}: the transcription does not add up: {wrong}")
    return {k: v for k, v in table.items() if sum(v.values())}, totals


def laredo(work: Path):
    """By precinct: many precincts have residents in two council districts. Webb County publishes scanned reports, so the two mayoral tables are transcribed (and checked against
    their row and column totals); the county marks both reports unofficial."""
    page = "https://www.webbcountytx.gov/DocumentCenter/View/"
    first, first_official = typed_table("laredo_2026_general.csv")
    last, last_official = typed_table("laredo_2026_runoff.csv")
    shapes = shapes_by(arcgis("https://services5.arcgis.com/D1b9JEuRv1YWSlLy/arcgis/rest/services/Voting_Districts_WFL1/FeatureServer/14", work / "precincts.geojson"),
                       lambda p: str(p["VTD"]).strip())
    areas = by_precinct({**first, **last}, shapes, place_outline(work, "4841464"))
    city = {
        "fips": "85", "geoid": "4841464", "counties": ["479"], "name": "Laredo", "timezone": CT, **TX_CLOSE, "incumbents": ["Victor D. Treviño"], "parties": {"Victor D. Treviño": "IND", "Alyssa Cigarroa": "DEM"}, "reporting_basis": "unofficial",
        "providers": {"citywide": "Webb County Elections (unofficial report)", "district": "Webb County Elections (unofficial report, by precinct)"},
        "sources": {"results": "Webb County Elections, precinct-by-precinct reports (scanned, unofficial)", "general": page + "12663", "boundaries": "Webb County voting precincts, cut to the city limits"},
    }
    rounds = [
        {"type": "PRIMARY", "date": "2026-11-03", "certified": "2026-11-10", "winner": None, "advanced": ["Alyssa Cigarroa", "Victor D. Treviño"], "official": first_official, "areas": first},
        {"type": "GENERAL", "date": "2026-12-12", "certified": "2026-12-21", "winner": "Victor D. Treviño", "advanced": [], "official": last_official, "areas": last},
    ]
    return city, rounds, areas


def canvass_rows(path: Path) -> dict:
    """The mayoral pages of a Nueces County canvass (scans carrying a text layer): {first word: [the figures after it]} for each precinct row and the Totals row, in page order.
    A table's columns run over two pages in the November report, so a precinct's figures are joined."""
    import fitz
    rows: dict = {}
    with fitz.open(path) as document:
        for page in document:
            words = page.get_text("words")
            if page.rotation not in (0, 270):
                raise SystemExit(f"{path.name}: a page is turned {page.rotation}")
            lines: list = []
            for word in sorted(words, key=lambda w: w[1] + w[3]):          # sideways pages keep their words in reading coordinates, so both kinds group by height
                middle = (word[1] + word[3]) / 2
                if lines and abs(lines[-1][0] - middle) < 4:
                    lines[-1][1].append((word[0], word[4]))
                else:
                    lines.append([middle, [(word[0], word[4])]])
            lines = [" ".join(w for _, w in sorted(found)) for _, found in lines]
            if not any(line.startswith("Mayor - Vote") for line in lines):
                continue
            for line in lines:
                found = re.fullmatch(r"(\d+|Totals) ([\d,]+(?: [\d,]+)*(?: [\d.]+%)?)", line)
                if found:
                    rows.setdefault(found.group(1), []).extend(int(f.replace(",", "")) for f in found.group(2).split() if not f.endswith("%"))
    return rows


def corpus_christi(work: Path):
    """By precinct, from the county canvass the council adopted: scans with a text layer, so every row has to add up and every column has to reach the Totals row."""
    files = "https://legistar.granicus.com/CorpusChristi/attachments/"
    general = fetch(files + "7557f731-f9c5-4de9-96ef-e1864e4d3538.pdf", work / "general_canvass.pdf")
    runoff = fetch(files + "668497e5-213d-4671-917c-e88d6f36fb17.pdf", work / "runoff_canvass.pdf")

    def table(path: Path, names: list[str], width: int, registered_at: int):
        rows = canvass_rows(path)
        totals = rows.pop("Totals")
        n = len(names)
        for key, row in [*rows.items(), ("Totals", totals)]:
            cast, under, over = row[n], row[n + 1], row[n + 2]
            ballots = row[registered_at - 1]
            if len(row) != width or sum(row[:n]) != cast or not 0 <= ballots - cast - under - over <= (10 if key == "Totals" else 2):   # a few ballots carry no mayoral line
                raise SystemExit(f"{path.name}: row {key} does not add up: {row}")
        for column in range(width):
            if sum(row[column] for row in rows.values()) != totals[column]:
                raise SystemExit(f"{path.name}: column {column + 1} does not reach the Totals row")
        votes = {k: dict(zip(names, row[:n])) for k, row in rows.items() if sum(row[:n])}
        return votes, dict(zip(names, totals[:n])), {k: row[registered_at] for k, row in rows.items()}

    # November's columns: the candidates, cast, under, over, absentee, early, election day | ballots, registered
    first, first_official, _ = table(general, ["Kaylynn Paxson", "David Ainsworth Sr.", "Paulette M. Guajardo", "Gil Hernandez", "Chelise Hyatt", "John Calkusic", "Dave Heasley"], 15, 14)
    # December's: the candidates, cast, under, over, absentee, early, election day, ballots, registered
    last, last_official, registered = table(runoff, ["Paulette M. Guajardo", "Gil Hernandez"], 10, 9)
    renamed = lambda votes: {("Paulette Guajardo" if n == "Paulette M. Guajardo" else n): v for n, v in votes.items()}
    first, last = {k: renamed(v) for k, v in first.items()}, {k: renamed(v) for k, v in last.items()}

    zipped = fetch("https://data.capitol.texas.gov/dataset/d04c72b9-16c4-4ab2-8c6d-c666d41e04b7/resource/b4d259ec-2842-401b-9160-2c1f8ad62c38/download/precincts26g.zip",
                   work / "precincts26g.zip")
    frame = geopandas.read_file(f"zip://{zipped.as_posix()}!Precincts26G.shp")
    frame = frame[frame["CNTY"] == 355].to_crs(4326)
    shapes = {str(int(row.PREC)): shapely.make_valid(row.geometry) for row in frame.itertuples()}
    areas = by_precinct({**first, **last}, shapes, place_outline(work, "4817000"), registered)
    city = {
        "fips": "79", "geoid": "4817000", "counties": ["355"], "name": "Corpus Christi", "timezone": CT, **TX_CLOSE, "incumbents": ["Paulette Guajardo"], "parties": {"Paulette Guajardo": "IND", "Gil Hernandez": "REP"},
        "providers": {"citywide": "City of Corpus Christi canvass (official)", "district": "Nueces County canvass adopted by the city council (official, by precinct)"},
        "registration": {"as_of": "2026-12-12", "note": "Registration by precinct in the city's 12 December 2026 runoff canvass."},
        "sources": {"results": "City of Corpus Christi, ordinances canvassing the elections, with the Nueces County canvass reports", "general": files + "668497e5-213d-4671-917c-e88d6f36fb17.pdf",
                    "boundaries": "Texas Legislative Council, precincts of the November 2026 election, cut to the city limits"},
    }
    rounds = [
        {"type": "PRIMARY", "date": "2026-11-03", "certified": "2026-11-17", "winner": None, "advanced": ["Paulette Guajardo", "Gil Hernandez"], "official": renamed(first_official), "areas": first},
        {"type": "GENERAL", "date": "2026-12-12", "certified": "2026-12-21", "winner": "Paulette Guajardo", "advanced": [], "official": renamed(last_official), "areas": last},
    ]
    return city, rounds, areas


def kentucky_recap(path: Path, contest: str) -> dict:
    """A Kentucky county's precinct recap: {precinct: {row label: votes}} for one contest. Every row gives its total and the five ways of voting that make it up, and the two have to
    agree. The contest runs on from page to page; only a new contest or a new precinct ends it."""
    rows: dict = {}
    precinct = title = None
    previous = ""
    heading = False
    for line in pdf_text(path).splitlines():
        line = line.strip("\f ").strip()
        if heading:                                             # the line after the county's name at the head of a page is the precinct
            precinct, heading = line, False
        elif line in ("Jefferson County", "Jefferson County, KY"):
            heading = True
        elif line.startswith("Vote For "):
            title = previous
        elif title == contest:
            found = re.fullmatch(r"(.+?) (\d[\d,]*) (\d[\d,]*) (\d[\d,]*) (\d[\d,]*) (\d[\d,]*) (\d[\d,]*)", line)
            if found:
                figures = [int(f.replace(",", "")) for f in found.groups()[1:]]
                if figures[0] != sum(figures[1:]):
                    raise SystemExit(f"{path.name}: precinct {precinct}: {line!r} does not add up")
                into = rows.setdefault(precinct, {})
                if found.group(1) in into:
                    raise SystemExit(f"{path.name}: precinct {precinct}: {found.group(1)} appears twice")
                into[found.group(1)] = figures[0]
        previous = line
    return rows


def louisville(work: Path):
    """By Metro Council district (all 26): the city's precinct map names each precinct's district, and every district council race on the same ballots agrees with it. A precinct
    the report splits by suburban city ("D117 JEF") stands in its own precinct's district. Louisville Metro is Jefferson County."""
    recaps = "https://elect.ky.gov/results/2020-2029/2026ElectionReports/"
    general = fetch(recaps + "GeneralRecaps/Jefferson.pdf", work / "general.pdf")
    primary = fetch(recaps + "PrimaryRecaps/Jefferson.pdf", work / "primary.pdf")
    layers = "https://gis.lojic.org/maps/rest/services/LojicSolutions/OpenDataPolitical/MapServer/"
    district_of = {str(f["properties"]["PRECINCT"]).strip(): int(f["properties"]["COUNDIST"]) for f in arcgis(layers + "6", work / "precincts.geojson")}

    seen: dict = {}                                                   # the check: each ballot's own council race against the map
    precinct, heading = None, False
    for line in pdf_text(general).splitlines():
        line = line.strip("\f ").strip()
        if heading:
            precinct, heading = line, False
        elif line == "Jefferson County":
            heading = True
        elif found := re.search(r"METRO COUNCIL - (\d+)(?:st|nd|rd|th) DISTRICT", line):
            seen[precinct] = int(found.group(1))
    wrong = [k for k, d in seen.items() if district_of[k.split()[0]] != d]
    if wrong or len(seen) < 300:
        raise SystemExit(f"Louisville: the precinct map and the council races disagree: {len(seen)} precincts, {wrong[:8]}")

    def read(path: Path, contest: str, names: dict):
        recap = kentucky_recap(path, contest)
        votes = {k: {shown: row[printed] for printed, shown in names.items()} for k, row in recap.items()}
        official = {shown: sum(v[shown] for v in votes.values()) for shown in names.values()}
        return grouped(votes, {k: district_of[k.split()[0]] for k in votes}), official

    last, last_official = read(general, "LOUISVILLE METRO MAYOR", {"Craig GREENBERG": "Craig Greenberg", "Shameka L. PARRISH-WRIGHT": "Shameka Parrish-Wright",
                                                                   "Write-In: Jeff YOCUM": "Jeff Yocum", "Write-In: JusAustin R. LANE": "JusAustin Lane"})
    first, first_official = read(primary, "LOUISVILLE MAYOR", {"Craig GREENBERG": "Craig Greenberg", "Shameka L. PARRISH-WRIGHT": "Shameka Parrish-Wright", "Tina BURNELL": "Tina Burnell",
                                                              "Bob DeVORE": "Bob DeVore", "Lisa M. Holliday HARRIS": "Lisa Holliday Harris", "Jody HURT": "Jody Hurt",
                                                              "Douglas LATTIMORE": "Douglas Lattimore", 'S. "The D" DATTILO': "S. Dattilo", "Matthew Solomon BAILEY": "Matthew Bailey"})
    county = county_shapes(work, "21", ["111"])["111"]
    shapes = shapes_by(arcgis(layers + "8", work / "districts.geojson"), lambda p: int(p["COUNDIST"]))
    areas = {d: {"name": f"District {d}", "geometry": land_inside(shape, county), "registered": None} for d, shape in shapes.items()}
    city = {
        "fips": "88", "geoid": "2148006", "counties": ["111"], "name": "Louisville", "timezone": ET, "close": "18:00", "close_note": "Kentucky's statutory poll-close time.",
        "incumbents": ["Craig Greenberg"], "parties": {"Craig Greenberg": "DEM", "Shameka Parrish-Wright": "DEM"},       # a nonpartisan ballot from 2026; both are Democrats
        "providers": {"citywide": "Jefferson County Clerk (official)", "district": "Jefferson County Clerk (official, precincts added by council district)"},
        "sources": {"results": "Jefferson County official precinct recaps, published by the Kentucky State Board of Elections", "general": recaps + "GeneralRecaps/Jefferson.pdf",
                    "boundaries": "LOJIC, Louisville Metro Council districts"},
    }
    rounds = [
        {"type": "PRIMARY", "date": "2026-05-19", "certified": "2026-05-22", "winner": None, "advanced": ["Craig Greenberg", "Shameka Parrish-Wright"], "official": first_official, "areas": first},
        {"type": "GENERAL", "date": "2026-11-03", "certified": "2026-11-18", "winner": "Craig Greenberg", "advanced": [], "official": last_official, "areas": last},
    ]
    return city, rounds, areas


def chandler(work: Path):
    """One area, the whole city: the council is elected at large, and no precinct figures can be had (Maricopa County's results site, the city's agenda system and the Secretary of
    State's canvass all refuse automated requests). Decided outright on 21 July. The city publishes the winner's certified figure; the runner-up's is Maricopa County's as Wikipedia
    reports it, and the two give the city's own percentage."""
    official = {"Matt Orlando": 25319, "Jeff Weninger": 17991}
    page = "https://www.chandleraz.gov/news-center/city-chandler-final-primary-election-results"
    areas = {"city": {"name": "City of Chandler", "geometry": place_outline(work, "0412000"), "registered": None}}
    city = {
        "fips": "77", "geoid": "0412000", "counties": ["013"], "name": "Chandler", "timezone": MT, "close": "19:00", "close_note": "Arizona's statutory poll-close time.",
        "incumbents": [],                                                    # Kevin Hartke was term-limited
        "parties": {"Jeff Weninger": "REP"},          # Wikipedia calls Orlando a Democrat, Ballotpedia an independent: none is shown and no flip is claimed
        "providers": {"citywide": "City of Chandler (winner); runner-up from Maricopa County as reported by Wikipedia (unofficial)",
                      "district": "Whole city, the same two figures (unofficial)"},
        "reporting_basis": "unofficial",
        "sources": {"results": "City of Chandler final primary election results; the runner-up's total from Maricopa County's results", "general": page,
                    "boundaries": "U.S. Census Bureau, city limits"},
    }
    return city, one_round(city, "2026-07-21", "2026-08-10", "Matt Orlando", official, {"city": official}), areas


CITIES = {"long_beach": long_beach, "arlington": arlington, "irving": irving, "lubbock": lubbock, "newark": newark, "anaheim": anaheim, "irvine": irvine, "santa_ana": santa_ana, "reno": reno, "raleigh": raleigh, "chula_vista": chula_vista, "oakland": oakland, "henderson": henderson, "north_las_vegas": north_las_vegas, "lexington": lexington, "port_st_lucie": port_st_lucie, "cape_coral": cape_coral, "frisco": frisco, "laredo": laredo, "corpus_christi": corpus_christi, "louisville": louisville, "chandler": chandler}


def main(argv: list[str]) -> None:
    work, wanted = Path(argv[0]), argv[1:] or list(CITIES)
    for key in wanted:
        folder = work / key
        folder.mkdir(parents=True, exist_ok=True)
        city, rounds, areas = CITIES[key](folder)
        finish(folder, {**city, "key": key}, rounds, areas)


if __name__ == "__main__":
    main(sys.argv[1:])
