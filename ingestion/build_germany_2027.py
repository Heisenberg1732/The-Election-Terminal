"""Builds the 2027 German state election maps: for each state, germany_<state>_constituencies.geojson (the same shape the 2026 files have, with no
candidates and no votes yet) and leg_germany_<state>_parties.json (what the shared polling builder matches poll columns against).

Boundaries, each the state's own or the same Eurostat source germany_states.geojson comes from -- never drawn by hand:
  * Nordrhein-Westfalen -- the 128 constituencies of the state returning officer's own 2022 shapefile; the Interior Ministry states the division is
    unchanged for 25 April 2027 (https://www.im.nrw/wahlkreiskarten-zur-landtagswahl-2027).
  * Schleswig-Holstein -- the 35 constituencies of the state's open-data 2022 shapefile (the division in force since 2015, expected to apply again).
  * Saarland -- its three electoral districts are whole Landkreise (Saarbrücken: the Regionalverband; Saarlouis: Saarlouis and Merzig-Wadern;
    Neunkirchen: Neunkirchen, St. Wendel and Saarpfalz), joined from Eurostat GISCO NUTS-3.
  * Bremen -- its two electoral areas are the cities of Bremen and Bremerhaven (Eurostat GISCO NUTS-3).
  * Niedersachsen -- the Landtag redrew the state into 90 constituencies in March 2026 and no official boundary files for them have been published
    (checked 2026-12-08), so the state is drawn as one outline. Add the real constituencies when the state publishes them; do not use the 2022 ones.

Parties and lead candidates come from germany_2027_parties.json (hand-checked, each with its source); portraits only from the portrait manifest.

Usage: python -m ingestion.build_germany_2027 --work WORK_DIR   (downloads into WORK_DIR; nothing from it is run)
"""
from __future__ import annotations

import argparse
import io
import json
import zipfile
from pathlib import Path

import geopandas as gpd
import requests
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.polygon import orient

from app.services.german_state_elections import STATES, YEAR, key_of
from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
PARTIES = Path(__file__).with_name("germany_2027_parties.json")
UA = {"User-Agent": "election-map-builder/1.0"}

NRW_URL = "https://www.wahlergebnisse.nrw/landtagswahlen/2022/wahlkreiskarten/16_LW2022_NRW_Wahlkreise.zip"
SH_URL = ("https://opendata.schleswig-holstein.de/dataset/321b9ed2-f325-4afc-80be-a228844870af/resource/5418c0c5-bb8d-47a8-9ab6-c9cef8a8be97/"
          "download/landtagswahlkreise_sh_2022.zip")
NUTS3_URL = "https://gisco-services.ec.europa.eu/distribution/v2/nuts/geojson/NUTS_RG_01M_2024_4326_LEVL_3.geojson"

SAARLAND_DISTRICTS = ((1, "Saarbrücken", ("DEC01",)), (2, "Saarlouis", ("DEC04", "DEC02")), (3, "Neunkirchen", ("DEC03", "DEC06", "DEC05")))
BREMEN_AREAS = ((1, "Bremen", ("DE501",)), (2, "Bremerhaven", ("DE502",)))
ATTRIBUTION = {
    "nordrhein_westfalen": "© Landeswahlleiterin Nordrhein-Westfalen",
    "schleswig_holstein": "© Statistisches Amt für Hamburg und Schleswig-Holstein",
    "saarland": "© EuroGeographics (Eurostat GISCO)",
    "bremen": "© EuroGeographics (Eurostat GISCO)",
    "niedersachsen": "© EuroGeographics (Eurostat GISCO)",
}


def _download(url: str, path: Path) -> bytes:
    if not path.exists():
        response = requests.get(url, headers=UA, timeout=300)
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
    return path.read_bytes()


def _shapefile(url: str, work: Path, name: str) -> gpd.GeoDataFrame:
    out = work / name
    with zipfile.ZipFile(io.BytesIO(_download(url, work / f"{name}.zip"))) as archive:
        archive.extractall(out)
    return gpd.read_file(next(out.rglob("*.shp")))


def _wound(geometry):
    """Every ring the way d3 expects it (clockwise outside) -- see scrape_germany_landtag_results._normalize_ring_winding."""
    if isinstance(geometry, Polygon):
        return orient(geometry, sign=-1.0)
    return MultiPolygon([orient(part, sign=-1.0) for part in geometry.geoms])


def _web(frame: gpd.GeoDataFrame, tolerance_m: float) -> gpd.GeoDataFrame:
    """Simplified in metres, then in longitude/latitude with d3's ring direction. Slivers the simplification would leave are dropped."""
    frame = frame.to_crs(25832)
    frame["geometry"] = frame.geometry.simplify(tolerance_m, preserve_topology=True)
    frame = frame.to_crs(4326)
    frame["geometry"] = frame.geometry.set_precision(0.00001).make_valid().apply(_wound)
    return frame


def _from_districts(nuts: gpd.GeoDataFrame, districts) -> gpd.GeoDataFrame:
    rows = []
    for number, name, codes in districts:
        parts = nuts[nuts["NUTS_ID"].isin(codes)]
        if len(parts) != len(codes):
            raise SystemExit(f"{name}: expected {codes}, found {sorted(parts['NUTS_ID'])}")
        rows.append({"number": number, "name": name, "geometry": parts.geometry.union_all()})
    return gpd.GeoDataFrame(rows, crs=nuts.crs)


def geometry_for(slug: str, work: Path) -> gpd.GeoDataFrame:
    """number, name, geometry -- the areas this state's map draws."""
    if slug == "nordrhein_westfalen":
        frame = _shapefile(NRW_URL, work, "nrw").rename(columns={"LWKNR": "number", "Name": "name"})
        expected, tolerance = 128, 60
    elif slug == "schleswig_holstein":
        frame = _shapefile(SH_URL, work, "sh").rename(columns={"WKNR": "number", "WKNAME": "name"})
        expected, tolerance = 35, 60
    elif slug in ("saarland", "bremen"):
        nuts = gpd.read_file(io.BytesIO(_download(NUTS3_URL, work / "nuts3.geojson")))
        frame = _from_districts(nuts, SAARLAND_DISTRICTS if slug == "saarland" else BREMEN_AREAS)
        expected, tolerance = (3, 40) if slug == "saarland" else (2, 20)
    else:                                              # Niedersachsen: the state's own outline, from the national map's file
        states = gpd.read_file(DATA / "germany_states.geojson")
        frame = states[states["id"] == "DE9"][["geometry"]].assign(number=1, name="Niedersachsen")
        frame = frame.set_crs(4326, allow_override=True)
        expected, tolerance = 1, 0
    if len(frame) != expected:
        raise SystemExit(f"{slug}: expected {expected} areas, found {len(frame)}")
    frame = frame[["number", "name", "geometry"]].assign(number=lambda f: f["number"].astype(int), name=lambda f: f["name"].str.strip())
    return _web(frame, tolerance).sort_values("number")


def parties_for(slug: str, table: dict) -> list[dict]:
    rows = []
    for row in table["states"][slug]:
        party = table["partyNames"][row["party"]]
        people = [{"name": n, "photo": portrait_manifest.canonical_for(n)} for n in row["leaders"]]
        # "article" is the title the poll tables link; the name shown drops its "(Germany)" disambiguator.
        entry = {"name": party["name"].removesuffix(" (Germany)"), "abbr": row["party"], "article": party["name"], "color": party["color"],
                 "leader": " & ".join(row["leaders"]) or None, "photo": people[0]["photo"] if people else None}
        if len(people) > 1:
            entry["coLeaders"] = people
        rows.append(entry)
    return rows


def build(work: Path) -> None:
    table = json.loads(PARTIES.read_text(encoding="utf-8"))
    for state in STATES:
        slug = state["slug"]
        frame = geometry_for(slug, work)
        parties = parties_for(slug, table)
        features = [{
            "type": "Feature", "id": int(row.number),
            "properties": {"id": int(row.number), "name": row.name, "candidates": [], "party_list": []},
            "geometry": row.geometry.__geo_interface__,
        } for row in frame.itertuples()]
        document = {
            "type": "FeatureCollection",
            "properties": {
                "source_attribution": ATTRIBUTION[slug], "election_date": state["date"], "election_year": YEAR,
                "boundaries_pending": slug == "niedersachsen",
                # The 2026 files' own shape, so the same sidebar reads it. Nothing is counted: every figure is null.
                "statewide_results": {"total_seats": None, "majority_seats": None, "parties": [{
                    "party": p["name"], "party_abbrev": p["abbr"], "color": p["color"], "leader": p["leader"], "photo": p["photo"],
                    **({"coLeaders": p["coLeaders"]} if "coLeaders" in p else {}),
                    "seats": None, "seat_change": None, "votes": None, "pct": None, "seats_before": None,
                } for p in parties]},
            },
            "features": features,
        }
        atomic_write_json(DATA / f"germany_{slug}_constituencies.geojson", document)
        page = state["article"].replace(" ", "_")
        atomic_write_json(DATA / f"leg_{key_of(state)}_parties.json",
                          {"sourceUrl": f"https://en.wikipedia.org/wiki/{page}", "sourceTitle": state["article"], "checked": table["checked"], "parties": parties})
        size = (DATA / f"germany_{slug}_constituencies.geojson").stat().st_size
        print(f"{slug}: {len(features)} areas, {len(parties)} parties, {sum(1 for p in parties if p['photo'])} portraits, {size // 1024} KB")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", required=True, type=Path)
    build(parser.parse_args(argv).work)


if __name__ == "__main__":
    main()
