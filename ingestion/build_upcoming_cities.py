"""The mayoral elections still to come (2027 and 2028) in the 100 largest cities (owner, 2026-12-26 and 2026-12-29): one file each, ingestion/local_elections/<city>_<year>.json, with the city's council districts
or wards as its areas, the dates of its rounds and how a round is decided. No candidates and no results: the declared-candidates updater (app/services/declared_candidates_city.py)
lists who is running, and the city results provider writes the count.

    python -m ingestion.build_upcoming_cities WORK [city ...]

WORK/<city>/ keeps what each map server publishes; a file missing there is downloaded once. Then `python -m ingestion.load_local_election FILE --apply` (on the server too).

Areas are the city's own council district or ward layer, clipped to the county coastline. Where no open layer can be read (Anchorage's and Huntsville's need a sign-in, Fort Wayne's site
refuses scripts) or the council is elected at large, the city is one area. A city that also voted in 2026 keeps that file's areas and registration figures ("prior").
"""

import json
import re
import sys
import zipfile
from pathlib import Path

import geopandas
import shapely

from app.services.local_places import CITY_CODES
from ingestion.city_mayor_common import OUT_DIR, PLACES_ZIP, arcgis, fetch, shapes_by
from ingestion.local_place_geometry import city_shapes, residents

ET, CT, MT, AZ, AK = "America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Anchorage"
PT, HI = "America/Los_Angeles", "Pacific/Honolulu"
STATE_FIPS = {"AK": "02", "AL": "01", "AZ": "04", "CA": "06", "CO": "08", "FL": "12", "HI": "15", "ID": "16", "IL": "17", "IN": "18", "KS": "20", "MD": "24", "MN": "27", "MO": "29",
              "NC": "37", "NE": "31", "NV": "32", "OH": "39", "OK": "40", "OR": "41", "PA": "42", "TN": "47", "TX": "48", "VA": "51", "WI": "55"}
CLOSES = {"AK": "20:00", "AL": "19:00", "AZ": "19:00", "CA": "20:00", "CO": "19:00", "FL": "19:00", "HI": "19:00", "ID": "20:00", "IL": "19:00", "IN": "18:00", "KS": "19:00",
          "MD": "20:00", "MN": "20:00", "MO": "19:00", "NC": "19:30", "NE": "20:00", "NV": "19:00", "OH": "19:30", "OK": "19:00", "OR": "20:00", "PA": "20:00", "TN": "19:00", "TX": "19:00",
          "VA": "19:00", "WI": "20:00"}

# How a round is decided. majority: a first round is won outright with more than half, otherwise the top two go to a runoff. forty_five: the same with 45% (Anchorage).
# top_two: a primary (or first round) always sends two on. plurality: most votes wins. A partisan city's primaries are one per party. ranked: ranked-choice, the count's own winner mark as it
# stands. districts: Richmond, where a winner must carry five of the nine council districts, so again only the count's marks say (one winner, or two going to a runoff).
CITIES: dict[str, dict] = {}


def city(key, fips, name, st, place, tz, rule, rounds, incumbent, party, *, layer=None, field=None, count=1, word="District", partisan=False, runoff=None, article=None, keep=None,
         where="1=1", label=None, prior=None):
    CITIES[key if key not in CITIES else f"{key}_{rounds[0][1][:4]}"] = {
        "key": key, "fips": fips, "name": name, "st": st, "place": place or name, "tz": tz, "rule": rule, "rounds": rounds, "incumbent": incumbent, "party": party,
        "layer": layer, "field": field, "count": count, "word": word, "partisan": partisan, "runoff": runoff, "keep": keep, "where": where, "label": label, "prior": prior,
        "article": article or f"{rounds[0][1][:4]} {name} mayoral election"}


AGOL = "https://services{}.arcgis.com/{}/arcgis/rest/services/{}/FeatureServer/{}"

# ---------- 2027 ----------
city("chicago", "A1", "Chicago", "IL", None, CT, "majority", [("PRIMARY", "2027-02-23")], "Brandon Johnson", "DEM", runoff="2027-04-06",
     layer=AGOL.format(7, "A03QrhyHnDaUmK0W", "Wards", 1), field="WARD", count=50, word="Ward")
city("madison", "A2", "Madison", "WI", None, CT, "top_two", [("PRIMARY", "2027-02-16"), ("GENERAL", "2027-04-06")], "Satya Rhodes-Conway", "DEM",
     layer="https://maps.cityofmadison.com/arcgis/rest/services/Public/OPEN_DATA/MapServer/10", field="ALD_DIST", count=20)
city("tampa", "A3", "Tampa", "FL", None, ET, "majority", [("PRIMARY", "2027-03-02")], "Jane Castor", "DEM", runoff="2027-04-27",
     layer="https://arcgis.tampagov.net/arcgis/rest/services/OpenData/Boundary/MapServer/0", field="DISTRICTID", count=4)
city("jacksonville", "A4", "Jacksonville", "FL", None, ET, "majority", [("PRIMARY", "2027-03-09")], "Donna Deegan", "DEM", runoff="2027-05-18",
     layer=AGOL.format(1, "NXfNVaFp7QMxnE3j", "CouncilDistricts", 0), field=None, count=14)
city("anchorage", "A5", "Anchorage", "AK", "Anchorage municipality", AK, "forty_five", [("PRIMARY", "2027-04-06")], "Suzanne LaFrance", "IND")
city("colorado_springs", "A6", "Colorado Springs", "CO", None, MT, "majority", [("PRIMARY", "2027-04-06")], "Yemi Mobolade", "IND", runoff="2027-05-18",
     layer=AGOL.format(9, "OizVks7Qhwn2qkCY", "Council_Districts_with_Contact_Info_view", 0), field="DISTRICT", count=6)
city("denver", "A7", "Denver", "CO", None, MT, "majority", [("PRIMARY", "2027-04-06")], "Mike Johnston", "DEM", runoff="2027-06-01",
     layer=AGOL.format(1, "zdB7qR0BtYrg0Xpl", "ODC_ADMN_COUNCILDIST_A", 3), field="DIST_NUM", count=11, keep=range(1, 12))
city("kansas_city", "A8", "Kansas City", "MO", None, CT, "top_two", [("PRIMARY", "2027-04-06"), ("GENERAL", "2027-06-22")], "Quinton Lucas", "DEM",
     layer="https://maps2.kcmo.org/kcgis/rest/services/Data_Layers/Council_Districts_2021/FeatureServer/0", field="DISTRICT", count=6)
city("lincoln", "A9", "Lincoln", "NE", None, CT, "top_two", [("PRIMARY", "2027-04-06"), ("GENERAL", "2027-05-04")], "Leirion Gaylor Baird", "DEM",
     layer="https://gis.lincoln.ne.gov/public/rest/services/Planning/Elections/MapServer/0", field="CCDIST", count=4, keep=range(1, 5))
city("fort_worth", "B1", "Fort Worth", "TX", None, CT, "majority", [("PRIMARY", "2027-05-01")], "Mattie Parker", "REP",
     layer="https://mapit.fortworthtexas.gov/ags/rest/services/CIVIC/OpenData_Boundaries/MapServer/2", field="DISTRICT", count=10)
city("garland", "B2", "Garland", "TX", None, CT, "majority", [("PRIMARY", "2027-05-01")], "Dylan Hedrick", "REP",
     layer="https://maps2.garlandtx.gov/server1/rest/services/BASEMAP/COUNCIL_DISTRICTS/MapServer/0", field="DISTRICT_NUMBER", count=8)
city("columbus", "B3", "Columbus", "OH", None, ET, "top_two", [("PRIMARY", "2027-05-04"), ("GENERAL", "2027-11-02")], "Andrew Ginther", "DEM",
     layer="https://maps2.columbus.gov/arcgis/rest/services/Schemas/BaseLayers/MapServer/3", field="DISTRICT", count=9)
city("indianapolis", "B4", "Indianapolis", "IN", "Indianapolis city (balance)", ET, "plurality", [("PRIMARY", "2027-05-04"), ("GENERAL", "2027-11-02")], "Joe Hogsett", "DEM",
     partisan=True, layer="https://gis.indy.gov/server/rest/services/OpenData/OpenData_Political/MapServer/1", field="COUNCIL", count=25)
city("fort_wayne", "B5", "Fort Wayne", "IN", None, ET, "plurality", [("PRIMARY", "2027-05-04"), ("GENERAL", "2027-11-02")], "Sharon Tucker", "DEM", partisan=True)
city("nashville", "B6", "Nashville", "TN", "Nashville-Davidson metropolitan government (balance)", CT, "majority", [("PRIMARY", "2027-08-05")], "Freddie O'Connell", "DEM",
     layer=AGOL.format(2, "HdTo6HJqh92wn4D8", "2022_Council_Districts_(Future)_view", 0), field="DISTRICT", count=35)
city("wichita", "B7", "Wichita", "KS", None, CT, "top_two", [("PRIMARY", "2027-08-03"), ("GENERAL", "2027-11-02")], "Lily Wu", "LIB",
     layer="https://gismaps.wichita.gov/ageweb/rest/services/COWGIS/Districts/MapServer/3", field="COUNCIL", count=6)
city("tucson", "B8", "Tucson", "AZ", None, AZ, "plurality", [("PRIMARY", "2027-07-20"), ("GENERAL", "2027-11-02")], "Regina Romero", "DEM", partisan=True,
     layer="https://mapdata.tucsonaz.gov/arcgis/rest/services/IT/ZoomTucson/MapServer/13", field="WARD", count=6, word="Ward")
city("charlotte", "B9", "Charlotte", "NC", None, ET, "plurality", [("PRIMARY", "2027-09-14"), ("GENERAL", "2027-11-02")], "Rob Harrington", "DEM", partisan=True,
     layer="https://gis.charlottenc.gov/arcgis/rest/services/PLN/CouncilDistricts/MapServer/0", field="District", count=7)
city("durham", "C1", "Durham", "NC", None, ET, "top_two", [("PRIMARY", "2027-10-05"), ("GENERAL", "2027-11-02")], "Leonardo Williams", "DEM",
     layer=AGOL.format(2, "G5vR3cOjh6g2Ed8E", "Electoral", 3), field="Ward", count=3, word="Ward")
city("memphis", "C2", "Memphis", "TN", None, CT, "plurality", [("GENERAL", "2027-10-07")], "Paul Young", "DEM",
     layer=AGOL.format(2, "saWmpKJIUAjyyNVc", "Council_Districts_2023", 0), field="CD", count=7)
city("aurora", "C3", "Aurora", "CO", None, MT, "plurality", [("GENERAL", "2027-11-02")], "Mike Coffman", "REP",
     layer="https://ags.auroragov.org/aurora/rest/services/OpenData/MapServer/22", field="WARDNUM", count=6, word="Ward")
city("boise", "C4", "Boise", "ID", "Boise City", MT, "majority", [("PRIMARY", "2027-11-02")], "Lauren McLean", "DEM",
     layer=AGOL.format(1, "WHM6qC35aMtyAAlN", "BoiseCityCouncilDistricts", 0), field="DistrictID", count=6)
city("dallas", "C5", "Dallas", "TX", None, CT, "majority", [("PRIMARY", "2027-11-02")], "Eric Johnson", "REP",
     layer=AGOL.format(2, "rwnOSbfKSwyTBcwN", "CouncilBoundaries_FeatureService", 0), field="DISTRICT", count=14)
city("houston", "C6", "Houston", "TX", None, CT, "majority", [("PRIMARY", "2027-11-02")], "John Whitmire", "DEM",
     layer=AGOL.format("", "NummVBqZSIJKUeVR", "Houston_Council_Districts_view", 2), field=None, count=11)
city("orlando", "C7", "Orlando", "FL", None, ET, "majority", [("PRIMARY", "2027-11-02")], "Buddy Dyer", "DEM",
     layer=AGOL.format(5, "mMuoPCaIYD4wEgDl", "OrlandoPoliticalCommDist", 0), field="CommissionerDistrictID", count=6)
city("philadelphia", "C8", "Philadelphia", "PA", None, ET, "plurality", [("PRIMARY", "2027-05-18"), ("GENERAL", "2027-11-02")], "Cherelle Parker", "DEM", partisan=True,
     layer=AGOL.format("", "fLeGjb7u4uXqeF9q", "Council_Districts_2024", 0), field="district", count=10)

# ---------- 2028 ----------
# Parties are the sitting mayor's where Wikipedia's article or list states it; "NP" where it does not (no hold or flip is then claimed).
NOV = "2028-11-07"
city("phoenix", "D1", "Phoenix", "AZ", None, AZ, "majority", [("PRIMARY", NOV)], "Kate Gallego", "DEM",
     layer="https://maps.phoenix.gov/pub/rest/services/Public/Council_Districts/MapServer/0", field="DISTRICT", count=8)
city("san_diego", "D2", "San Diego", "CA", None, PT, "top_two", [("PRIMARY", "2028-03-07"), ("GENERAL", NOV)], "Todd Gloria", "DEM",
     layer="https://seshat.datasd.org/gis_city_council_districts/council_districts_datasd.geojson", field="district", count=9)
city("austin", "D3", "Austin", "TX", None, CT, "majority", [("PRIMARY", NOV)], "Kirk Watson", "DEM",
     layer=AGOL.format("", "0L95CJ0VTaxqcmED", "BOUNDARIES_single_member_districts", 0), field="COUNCIL_DISTRICT", count=10)
city("san_jose", "D4", "San Jose", "CA", None, PT, "majority", [("PRIMARY", "2028-03-07"), ("GENERAL", NOV)], "Matt Mahan", "DEM",
     layer="https://geo.sanjoseca.gov/server/rest/services/OPN/OPN_OpenDataService/MapServer/120", field="DISTRICT", count=10)
city("san_francisco", "D5", "San Francisco", "CA", None, PT, "ranked", [("GENERAL", NOV)], "Daniel Lurie", "DEM",
     layer=AGOL.format("", "Zs2aNLFN00jrS4gG", "Current_Supervisor_Districts", 0), field="supervisor", count=11)
city("el_paso", "D6", "El Paso", "TX", None, "America/Denver", "majority", [("PRIMARY", NOV)], "Renard Johnson", "DEM",
     layer="https://gis.elpasotexas.gov/arcgis/rest/services/RepresentativeDistricts/MapServer/0", field="DISTRICT", count=8)
city("las_vegas", "D7", "Las Vegas", "NV", None, PT, "majority", [("PRIMARY", "2028-06-13"), ("GENERAL", NOV)], "Shelley Berkley", "DEM",
     layer=AGOL.format(1, "F1v0ufATbBQScMtY", "Council_Wards", 337), field="WARD", count=6, word="Ward", keep=range(1, 7))
city("portland", "D8", "Portland", "OR", None, PT, "ranked", [("GENERAL", NOV)], "Keith Wilson", "DEM",
     layer="https://www.portlandmaps.com/od/rest/services/COP_OpenData_Boundary/MapServer/1413", field="DISTRICT", count=4,
     article="2028 Portland, Oregon mayoral election")
city("baltimore", "D9", "Baltimore", "MD", None, ET, "plurality", [("PRIMARY", "2028-04-25"), ("GENERAL", NOV)], "Brandon Scott", "DEM", partisan=True,
     layer=AGOL.format(1, "UWYHeuuJISiGmgXx", "City_Council_District", 0), field="area_name", count=14)
city("milwaukee", "E1", "Milwaukee", "WI", None, CT, "top_two", [("PRIMARY", "2028-02-15"), ("GENERAL", "2028-04-04")], "Cavalier Johnson", "DEM",
     layer="https://milwaukeemaps.milwaukee.gov/arcgis/rest/services/election/alderman/MapServer/0", field="DISTRICT", count=15)
city("fresno", "E2", "Fresno", "CA", None, PT, "majority", [("PRIMARY", "2028-03-07"), ("GENERAL", NOV)], "Jerry Dyer", "REP",
     layer=AGOL.format(3, "ibgDyuD2DLBge82s", "Fresno_City_Council_Districts", 0), field="COUNCIL_DISTRICT", count=7)
city("sacramento", "E3", "Sacramento", "CA", None, PT, "majority", [("PRIMARY", "2028-03-07"), ("GENERAL", NOV)], "Kevin McCarty", "DEM",
     layer=AGOL.format(5, "54falWtcpty3V47Z", "Council_Districts", 0), field="DISTNUM", count=8)
city("mesa", "E4", "Mesa", "AZ", None, AZ, "majority", [("PRIMARY", "2028-07-18"), ("GENERAL", NOV)], "Mark Freeman", "REP",
     layer=AGOL.format(2, "1gVyYKfYgW5Nxb1V", "MesaCouncilDistricts", 0), field="DISTRICT", count=6)
city("virginia_beach", "E5", "Virginia Beach", "VA", None, ET, "plurality", [("GENERAL", NOV)], "Bobby Dyer", "REP",
     layer=AGOL.format(2, "CyVvlIiUfRBmMQuu", "2022_City_Council_Districts_Map", 0), field="District", count=10)
city("bakersfield", "E6", "Bakersfield", "CA", None, PT, "majority", [("PRIMARY", "2028-03-07"), ("GENERAL", NOV)], "Karen Goh", "REP",
     layer="https://gis.bakersfieldcity.us/webmaps/rest/services/General/Boundary/MapServer/5", field="WARD_ID", count=7, word="Ward")
city("tulsa", "E7", "Tulsa", "OK", None, CT, "majority", [("PRIMARY", "2028-08-22"), ("GENERAL", NOV)], "Monroe Nichols", "DEM",
     layer=AGOL.format(2, "XkZ90iCdbTJ9oNXl", "Council_Districts", 0), field="DISTRICTID", count=9)
city("honolulu", "E8", "Honolulu", "HI", "Urban Honolulu", HI, "majority", [("PRIMARY", "2028-08-12"), ("GENERAL", NOV)], "Rick Blangiardi", "IND",
     layer="https://services.arcgis.com/tNJpAOha4mODLkXz/arcgis/rest/services/AdministrativePolitical/FeatureServer/1", field="district_number", count=9)
city("stockton", "E9", "Stockton", "CA", None, PT, "majority", [("PRIMARY", "2028-03-07"), ("GENERAL", NOV)], "Christina Fugazi", "NP",
     layer="https://gisportal.stocktonca.gov/arcgis2/rest/services/GeoHub/GeoHub/FeatureServer/4", field="District", count=6)
city("riverside", "F1", "Riverside", "CA", None, PT, "majority", [("PRIMARY", "2028-03-07"), ("GENERAL", NOV)], "Patricia Lock Dawson", "NP",
     layer=AGOL.format("", "Fu2oOWg1Aw7azh41", "WardBoundary", 0), field="WardNumber", count=7, word="Ward")
city("st_paul", "F2", "St. Paul", "MN", None, CT, "ranked", [("GENERAL", NOV)], "Kaohly Her", "DEM",
     layer=AGOL.format(1, "9meaaHE3uiba0zr8", "Council_Ward", 0), field="district", count=7, word="Ward", article="2028 Saint Paul mayoral election")
city("gilbert", "F3", "Gilbert", "AZ", None, AZ, "majority", [("PRIMARY", "2028-07-18"), ("GENERAL", NOV)], "Scott Anderson", "NP")
city("glendale", "F4", "Glendale", "AZ", None, AZ, "majority", [("PRIMARY", "2028-07-18"), ("GENERAL", NOV)], "Jerry Weiers", "REP",
     layer=AGOL.format("", "ykpntM6e3tHvzKRJ", "Maricopa_County_City_Council_Districts", 0), field="BdName", count=6, where="Juris='GLENDALE'",
     label=lambda value: str(value or "").split("-", 1)[-1].strip().title() or None, article="2028 Glendale, Arizona mayoral election")
city("winston_salem", "F5", "Winston-Salem", "NC", None, ET, "plurality", [("PRIMARY", "2028-03-07"), ("GENERAL", NOV)], "Allen Joines", "DEM", partisan=True,
     layer="https://arcgis2.cityofws.org/arcgissmwa02/rest/services/OICv2/Boundaries2/MapServer/0", field="WARD", count=8, word="Ward",
     label=lambda value: str(value or "").strip().title() or None)
city("chesapeake", "F6", "Chesapeake", "VA", None, ET, "plurality", [("GENERAL", NOV)], "Rick West", "REP")
city("scottsdale", "F7", "Scottsdale", "AZ", None, AZ, "majority", [("PRIMARY", "2028-07-18"), ("GENERAL", NOV)], "Lisa Borowsky", "REP")
city("richmond", "F8", "Richmond", "VA", None, ET, "districts", [("PRIMARY", NOV)], "Danny Avula", "DEM", runoff="2028-12-19",
     layer=AGOL.format(1, "k3vhq11XkBNeeOfM", "CouncilDistricts", 0), field="Name", count=9, article="2028 Richmond, Virginia mayoral election")
city("huntsville", "F9", "Huntsville", "AL", None, CT, "majority", [("PRIMARY", "2028-08-22")], "Tommy Battle", "REP", runoff="2028-09-19")
# The four that also voted in 2026 (two-year terms, or a May election) keep their 2026 codes, areas and registration figures.
city("irvine", "83", "Irvine", "CA", None, PT, "plurality", [("GENERAL", NOV)], "Larry Agran", "DEM", prior="irvine_2026")
city("santa_ana", "99", "Santa Ana", "CA", None, PT, "plurality", [("GENERAL", NOV)], "Dan Shimell", "DEM", prior="santa_ana_2026")
city("lubbock", "89", "Lubbock", "TX", None, CT, "majority", [("PRIMARY", "2028-05-06")], "Mark McBrayer", "REP", prior="lubbock_2026")
city("corpus_christi", "79", "Corpus Christi", "TX", None, CT, "majority", [("PRIMARY", NOV)], "Paulette Guajardo", "IND", prior="corpus_christi_2026")

FIELDS = ("ward", "WARD", "Ward", "DISTRICT", "District", "district", "DIST_NUM", "DISTRICTID", "DistrictID", "DIST_ID", "DISTRICT_NUMBER", "ALD_DIST", "CCDIST", "CommissionerDistrictID", "ID")


def layer_features(spec: dict, path: Path) -> list[dict]:
    """A city's district layer: a map server's, or a published GeoJSON file."""
    if spec["layer"].endswith(".geojson"):
        return json.loads(fetch(spec["layer"], path).read_text(encoding="utf-8"))["features"]
    return arcgis(spec["layer"], path, spec["where"])


def district_label(value) -> str | None:
    """A layer's district value as a number ("7") or a single letter (Houston's "A" to "K", where "I" is a letter and not a one), or nothing."""
    text = str(value if value is not None else "").strip()
    found = re.search(r"\d+", text)
    if found:
        return str(int(found.group())) if int(found.group()) else None
    word = re.sub(r"(?i)^(district|ward)\s+", "", text).strip().upper()
    return word if len(word) == 1 and word.isalpha() else None


def districts_of(spec: dict, work: Path) -> dict[str, shapely.Geometry]:
    features = layer_features(spec, work / "districts.geojson")
    fields = [spec["field"]] if spec["field"] else [f for f in FIELDS if f in features[0]["properties"]]
    for field in fields:
        label = spec["label"] or district_label
        found = shapes_by(features, lambda p: label(p.get(field)))
        if spec["keep"]:
            found = {k: v for k, v in found.items() if k.isdigit() and int(k) in spec["keep"]}
        if len(found) == spec["count"]:
            return found
    raise SystemExit(f"{spec['name']}: expected {spec['count']} areas; the layer's fields are {sorted(features[0]['properties'])}")


def places(work: Path, state: str) -> geopandas.GeoDataFrame:
    path = fetch(PLACES_ZIP.format(state=state), work / f"places_{state}.zip")
    with zipfile.ZipFile(path) as archive:
        name = next(n for n in archive.namelist() if n.endswith(".shp"))
    return geopandas.read_file(f"zip://{path.as_posix()}!{name}").to_crs(4326)


def counties(work: Path, state: str) -> geopandas.GeoDataFrame:
    path = fetch("https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_county_500k.zip", work / "counties.zip")
    with zipfile.ZipFile(path) as archive:
        name = next(n for n in archive.namelist() if n.endswith(".shp"))
    frame = geopandas.read_file(f"zip://{path.as_posix()}!{name}").to_crs(4326)
    return frame[frame["STATEFP"] == state]


def polygons_only(geometry: shapely.Geometry) -> shapely.Geometry:
    return shapely.union_all([p for p in shapely.get_parts(shapely.make_valid(geometry)) if p.geom_type in ("Polygon", "MultiPolygon")])


def build(key: str, root: Path) -> Path:
    spec = CITIES[key]
    key = spec["key"]
    if spec["fips"] not in CITY_CODES:
        raise SystemExit(f"{spec['fips']} is not listed in app/services/local_places.py")
    if spec["prior"]:
        return build_again(spec)
    work = root / key
    work.mkdir(parents=True, exist_ok=True)
    state = STATE_FIPS[spec["st"]]
    frame = places(root, state)
    found = frame[(frame["NAME"] == spec["place"]) | (frame["NAMELSAD"] == spec["place"])]
    if len(found) != 1:
        found = frame[frame["NAMELSAD"] == f"{spec['place']} city"]
    if len(found) != 1:
        raise SystemExit(f"{spec['name']}: {len(found)} Census places called {spec['place']!r}")
    geoid, limits = found.iloc[0]["GEOID"], shapely.make_valid(found.geometry.union_all())
    shapes = districts_of(spec, work) if spec["layer"] else {"1": limits}
    whole = shapely.union_all(list(shapes.values()))
    around = counties(root, state)
    inside = [row for row in around.itertuples() if shapely.make_valid(row.geometry).intersection(whole).area > 0.01 * whole.area]
    if not inside:
        raise SystemExit(f"{spec['name']}: the areas lie in no county of {spec['st']}")
    land = shapely.union_all([shapely.make_valid(row.geometry) for row in inside])
    shapes = {k: polygons_only(v.intersection(land)) for k, v in shapes.items()}
    if whole.intersection(limits).area < 0.5 * min(whole.area, limits.area):
        raise SystemExit(f"{spec['name']}: the district layer does not lie on the city")
    order = sorted(shapes, key=lambda k: (not k.isdigit(), int(k) if k.isdigit() else 0, k))
    code = {k: f"{spec['fips']}{n:03d}" for n, k in enumerate(order, 1)}
    geometries = {code[k]: shapes[k] for k in order}
    outlines = city_shapes(geometries)
    county_codes = sorted(row.COUNTYFP for row in inside)
    population = residents(work, state, county_codes, geometries)
    single = not spec["layer"]
    def area_name(k: str) -> str:
        if single:
            return spec["name"]
        return f"{k} {spec['word']}" if spec["label"] else f"{spec['word']} {k}"         # "Cholla District", "East Ward"

    districts = [{"number": n, "fips": code[k], "name": area_name(k), "population": population[code[k]], "geometry": outlines[code[k]]} for n, k in enumerate(order, 1)]
    boundaries = spec["layer"] or "U.S. Census Bureau, city limits"
    return write(spec, districts, boundaries, "U.S. Census Bureau, 2020 Census blocks", geoid, county_codes, {})


def build_again(spec: dict) -> Path:
    """A city that also voted in 2026: that file's areas, registration and sources, unchanged, so loading this one leaves the 2026 pages as they are."""
    held = json.loads((OUT_DIR / f"{spec['prior']}.json").read_text(encoding="utf-8"))
    if held["fips"] != spec["fips"]:
        raise SystemExit(f"{spec['prior']}.json is for {held['fips']}, not {spec['fips']}")
    extra = {"registration": held["registration"]} if held.get("registration") else {}
    return write(spec, held["districts"], held["sources"].get("boundaries"), held["sources"].get("population"), None, [], extra)


def write(spec: dict, districts: list[dict], boundaries, population_source, geoid, county_codes: list[str], extra: dict) -> Path:
    year = spec["rounds"][0][1][:4]
    data = {
        "fips": spec["fips"], "name": spec["name"], "abbr": CITY_CODES[spec["fips"]], "timezone": spec["tz"], "office": "GOVERNOR",
        "incumbents": [spec["incumbent"]], "parties": {} if spec["party"] == "NP" else {spec["incumbent"]: spec["party"]}, "previous_party": None if spec["party"] == "NP" else spec["party"],
        "providers": {"citywide": "civicAPI (city mayor)", "district": "City election office (by district)"},
        "close": CLOSES[spec["st"]], "close_note": f"Polls close at this local time in {spec['st']}.", "reporting_basis": "live",
        "sources": {k: v for k, v in (("general", "https://en.wikipedia.org/wiki/" + spec["article"].replace(" ", "_")), ("boundaries", boundaries), ("population", population_source)) if v},
        "upcoming": {"state": spec["st"], "rule": spec["rule"], "partisan": spec["partisan"], "runoff": spec["runoff"], "article": spec["article"], "geoid": geoid,
                     "counties": county_codes},
        "districts": districts,
        "races": [{"type": kind, "date": date, "upcoming": True} for kind, date in spec["rounds"]],
        **extra,
    }
    out = OUT_DIR / f"{spec['key']}_{year}.json"
    out.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    residents_held = sum(d.get("population") or 0 for d in districts)
    print(f"wrote {out.name} ({out.stat().st_size:,} bytes): {len(districts)} areas, {residents_held:,} residents, counties {county_codes}")
    return out


def main(argv: list[str]) -> None:
    root = Path(argv[0])
    failed = []
    for key in argv[1:] or list(CITIES):
        try:
            build(key, root)
        except (SystemExit, Exception) as exc:                 # one city's map server failing must not stop the others
            failed.append(f"{key}: {type(exc).__name__}: {exc}"[:600])
    for line in failed:
        print("FAILED", line)


if __name__ == "__main__":
    main(sys.argv[1:])
