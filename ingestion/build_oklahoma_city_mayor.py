"""Builds ingestion/local_elections/oklahoma_city_2026.json: the 10 February 2026 Oklahoma City mayoral election, by the four county parts of the city.

Two Census Bureau cartographic boundary files, saved into one folder (WORK):
  cb_2024_40_place_500k.zip   https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_40_place_500k.zip
  cb_2024_us_county_500k.zip  https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_county_500k.zip

  blocks.json                 the four counties' 2020 Census blocks (fetched from TIGERweb by the first run): each part's residents, for the 3D map's heights

    python -m ingestion.build_oklahoma_city_mayor WORK

THE FIGURES ARE UNOFFICIAL ELECTION-NIGHT FIGURES. The Oklahoma State Election Board's results site refuses automated requests, so the county totals below are those of Wikipedia's "2026 Oklahoma
City mayoral election", which cites the Board's unofficial results (read 24 December 2026). Ballotpedia and the city give 33,608 and 5,252 (18 votes fewer in all), with no county breakdown.
No ward or precinct figures could be had: if the Board's precinct export is saved by hand, the map can be rebuilt by ward.
"""

import json
import sys
import zipfile
from pathlib import Path

import geopandas
import shapely

from ingestion.local_place_geometry import city_shapes, residents

OUT = Path(__file__).resolve().parent / "local_elections" / "oklahoma_city_2026.json"
FIPS = "93"
PLACE = "4055000"
CITYWIDE = {"David Holt": 33625, "Matthew Pallares": 5253}
# county FIPS -> (name, votes)
COUNTIES = {
    "40017": ("Canadian County", {"David Holt": 2185, "Matthew Pallares": 344}),
    "40027": ("Cleveland County", {"David Holt": 2354, "Matthew Pallares": 366}),
    "40109": ("Oklahoma County", {"David Holt": 29082, "Matthew Pallares": 4543}),
    "40125": ("Pottawatomie County", {"David Holt": 4, "Matthew Pallares": 0}),
}


def read(work: Path, name: str, column: str, values: list[str]) -> dict[str, shapely.Geometry]:
    with zipfile.ZipFile(work / name) as archive:
        shp = next(n for n in archive.namelist() if n.endswith(".shp"))
    frame = geopandas.read_file(f"zip://{(work / name).as_posix()}!{shp}").to_crs(4326)
    found = {row[column]: shapely.make_valid(row.geometry) for _, row in frame[frame[column].isin(values)].iterrows()}
    if set(found) != set(values):
        raise SystemExit(f"{name}: expected {values}, found {sorted(found)}")
    return found


def main(work: Path) -> None:
    for name, total in CITYWIDE.items():
        summed = sum(votes[name] for _, votes in COUNTIES.values())
        if summed != total:
            raise SystemExit(f"{name}: the counties add up to {summed:,}, the citywide figure is {total:,}")
    city = read(work, "cb_2024_40_place_500k.zip", "GEOID", [PLACE])[PLACE]
    counties = read(work, "cb_2024_us_county_500k.zip", "GEOID", list(COUNTIES))
    parts = {}
    for fips, county in counties.items():
        inside = shapely.make_valid(city.intersection(county))
        parts[fips] = shapely.union_all([p for p in shapely.get_parts(inside) if p.geom_type in ("Polygon", "MultiPolygon")])
        if parts[fips].is_empty:
            raise SystemExit(f"the city has no land in county {fips}")
    outlines = city_shapes(parts)
    population = residents(work, "40", [fips[2:] for fips in ("40017", "40027", "40109", "40125")], parts)
    districts = [{"number": int(fips[2:]), "fips": FIPS + fips[2:], "name": COUNTIES[fips][0], "population": population[fips], "geometry": outlines[fips]} for fips in sorted(COUNTIES)]
    data = {
        "fips": FIPS, "name": "Oklahoma City", "abbr": "XO", "timezone": "America/Chicago", "office": "GOVERNOR", "incumbents": ["David Holt"], "parties": {"David Holt": "REP"},
        "providers": {"citywide": "Oklahoma State Election Board, unofficial results (via Wikipedia)", "district": "Oklahoma State Election Board, unofficial results (via Wikipedia, by county)"},
        "close": "19:00", "close_note": "Oklahoma's statutory poll-close time.",
        "reporting_basis": "wikipedia_election_box",
        "sources": {
            "results": "Oklahoma State Election Board, unofficial results, by county (as given by Wikipedia)",
            "general": "https://en.wikipedia.org/wiki/2026_Oklahoma_City_mayoral_election",
            "boundaries": "U.S. Census Bureau cartographic boundaries (2024): the city cut at the county lines",
            "population": "U.S. Census Bureau, 2020 Census blocks",
        },
        "districts": districts,
        "races": [{"type": "GENERAL", "date": "2026-02-10", "certified": "2026-02-10", "advanced": [], "winner": "David Holt", "totals": CITYWIDE,
                   "districts": {FIPS + fips[2:]: votes for fips, (_, votes) in sorted(COUNTIES.items())}}],
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes): {len(districts)} county parts, residents {population}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
