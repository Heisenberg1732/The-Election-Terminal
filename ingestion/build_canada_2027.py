"""Builds the 2027 Canadian provincial/territorial general elections' map data (Manitoba, Alberta, Prince Edward Island, Northwest Territories):

  app/static/data/leg_canada_<key>_units.geojson   the ridings / electoral districts, each with its CURRENT holder (name + party) and that party's colour
  app/static/data/leg_canada_<key>_parties.json    the parties of the sitting Legislative Assembly with leader, portrait and CURRENT seat count

Sources (nothing here is a vote, a poll or a forecast -- no 2027 votes exist yet):
  Boundaries  Manitoba   Elections Manitoba "2018 Final Electoral Divisions" shapefiles (rural + Winnipeg, 25 + 32 = 57), EPSG:26914 reprojected
              Alberta    Represent / Elections Alberta 2017 divisions (the file the referendum map already uses, 87)
              PEI        Government of PEI "Electoral District Boundaries" feature service (27)
              NWT        GNWT Geomatics "Electoral District" layer (19 districts, 2023). The Electoral Boundaries Commission's final report (tabled 27 Feb 2026)
                         recommends 22 districts for 2027 but publishes no digital boundaries: the 19 current districts are drawn, and the manifest says so.
  Members     Represent (represent.opennorth.ca) representative sets for each legislature: the sitting MLA, party and district of each riding. A riding with no
              sitting member (a vacancy) is left uncoloured and counted as vacant.
  Parties     leaders and their order from English Wikipedia's article for the coming election (infobox); colours from each party's own Wikipedia article.

Usage: python -m ingestion.build_canada_2027 [key ...]
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
import zipfile
from pathlib import Path

import geopandas as gpd
import requests
import shapely
from shapely.geometry import mapping

from ingestion.atomic_write import atomic_write_json
import html

from ingestion.build_italy_parties import NEUTRAL, _api, leader_photos

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
WORK = ROOT / "data" / "canada27"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
REPRESENT = "https://represent.opennorth.ca/representatives/{set}/?limit=200"
INDEPENDENT_COLOR = "#c3c7cd"       # not the key's "tied" grey
# Wikipedia's {{Canadian party colour|<jurisdiction>|<party>}} (the template every Canadian election article uses): the colour code each party is looked up by
COLOUR_CODE = {
    "New Democratic Party of Manitoba": ("MB", "NDP"), "Progressive Conservative Party of Manitoba": ("MB", "PC"), "Manitoba Liberal Party": ("MB", "Liberal"),
    "United Conservative Party": ("AB", "UCP"), "Alberta New Democratic Party": ("AB", "NDP"), "Progressive Tory Party of Alberta": ("AB", "Progressive Tory"),
    "Progressive Conservative Party of Prince Edward Island": ("PE", "PC"), "Liberal Party of Prince Edward Island": ("PE", "Liberal"),
    "Green Party of Prince Edward Island": ("PE", "Green"),
}


def party_colours(articles: list[str]) -> dict[str, str]:
    text = "\n".join(f"{i}|{{{{Canadian party colour|{COLOUR_CODE[a][0]}|{COLOUR_CODE[a][1]}}}}}" for i, a in enumerate(articles))
    out = _api({"action": "expandtemplates", "text": text, "prop": "wikitext"})
    result = {}
    for line in html.unescape((out.get("expandtemplates") or {}).get("wikitext", "")).replace("<nowiki>", "").replace("</nowiki>", "").split("\n"):
        idx, _, value = line.partition("|")
        if idx.isdigit() and int(idx) < len(articles) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value.strip()):
            result[articles[int(idx)]] = value.strip()
    return result

# parties: (Represent party_name(s) it covers, display name, abbreviation, Wikipedia article for the colour, leader's Wikipedia title, leader as the article names them, note)
CONFIG = {
    "canada_manitoba": dict(
        province="Manitoba", provId="manitoba", rep="manitoba-legislature", article="44th Manitoba general election", expect=57,
        parties=[(["New Democratic Party of Manitoba"], "New Democratic Party of Manitoba", "NDP", "New Democratic Party of Manitoba", "Wab Kinew", "Wab Kinew", None),
                 (["Progressive Conservative Party of Manitoba"], "Progressive Conservative Party of Manitoba", "PC", "Progressive Conservative Party of Manitoba", "Konrad Narth", "Konrad Narth", "interim leader"),
                 (["Liberal Party of Manitoba", "Manitoba Liberal Party", "Independent Liberal"], "Manitoba Liberal Party", "Liberal", "Manitoba Liberal Party", "Willard Reaves", "Willard Reaves", None)]),
    "canada_alberta": dict(
        province="Alberta", provId="alberta", rep="alberta-legislature", article="32nd Alberta general election", expect=87,
        parties=[(["United Conservative Party"], "United Conservative Party", "UCP", "United Conservative Party", "Danielle Smith", "Danielle Smith", None),
                 (["Alberta New Democratic Party"], "Alberta New Democratic Party", "NDP", "Alberta New Democratic Party", "Naheed Nenshi", "Naheed Nenshi", None),
                 (["Alberta Party", "Progressive Tory Party of Alberta"], "Progressive Tory Party of Alberta", "Progressive Tory", "Progressive Tory Party of Alberta",
                  "Peter Guthrie (politician)", "Peter Guthrie", "formerly the Alberta Party")]),
    "canada_pei": dict(
        province="Prince Edward Island", provId="prince_edward_island", rep="pei-legislature", article="68th Prince Edward Island general election", expect=27,
        parties=[(["Progressive Conservative Party of Prince Edward Island"], "Progressive Conservative Party of Prince Edward Island", "PC", "Progressive Conservative Party of Prince Edward Island", "Rob Lantz", "Rob Lantz", None),
                 (["Liberal Party of Prince Edward Island"], "Liberal Party of Prince Edward Island", "Liberal", "Liberal Party of Prince Edward Island", "Hal Perry (politician)", "Hal Perry", "interim leader"),
                 (["Green Party of Prince Edward Island"], "Green Party of Prince Edward Island", "Green", "Green Party of Prince Edward Island", "Matt MacFarlane", "Matt MacFarlane", None)]),
    "canada_nwt": dict(province="Northwest Territories", provId="northwest_territories", rep="northwest-territories-legislature", article="2027 Northwest Territories general election", expect=19, parties=[]),
}


def norm(name: str) -> str:
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    name = re.sub(r"\s*[-–—]\s*", "-", name)
    return re.sub(r"[^a-z0-9-]+", " ", name).strip()


def download(url: str, dest: Path) -> Path:
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=300)
        r.raise_for_status()
        dest.write_bytes(r.content)
    return dest


def boundaries(key: str) -> gpd.GeoDataFrame:
    """GeoDataFrame in EPSG:4326 with columns id, name, geometry."""
    if key == "canada_manitoba":
        frames = []
        for z in ("2018_Final_ED_Manitoba_Public_Urban", "2018_Final_ED_Winnipeg_Public_Urban"):
            zp = download(f"https://www.electionsmanitoba.ca/downloads/{z}.zip", WORK / f"{z}.zip")
            out = WORK / z
            zipfile.ZipFile(zp).extractall(out)
            frames.append(gpd.read_file(next(out.glob("*.shp"))).to_crs(4326))
        g = gpd.GeoDataFrame(__import__("pandas").concat(frames, ignore_index=True), crs=4326)
        g["name"] = g["ED"].str.strip()
        g["id"] = g["name"]
    elif key == "canada_alberta":
        g = gpd.read_file(DATA / "alberta_ridings.geojson")
        g["id"] = g["id"].astype(str)
    elif key == "canada_pei":
        zp = download("https://services9.arcgis.com/zow9Ot3ujGSyJI3C/arcgis/rest/services/Electoral_Districts_Features/FeatureServer/0/query?where=1%3D1&outFields=*&outSR=4326&f=geojson", WORK / "pei.geojson")
        g = gpd.read_file(zp)
        g["name"] = g["DISTRICT"].str.strip()
        g["id"] = g["DIST_NO"].astype(str)
    else:
        zp = download("https://www.apps.geomatics.gov.nt.ca/arcgis/rest/services/GNWT/Boundaries_LCC/MapServer/2/query?where=1%3D1&outFields=*&outSR=4326&f=geojson", WORK / "nwt.geojson")
        g = gpd.read_file(zp)
        g["name"] = g["ED"].str.strip()
        g["id"] = g["name"]
    return g[["id", "name", "geometry"]].reset_index(drop=True)


def simplified(g: gpd.GeoDataFrame, tolerance: float) -> list:
    geoms = [shapely.make_valid(x) for x in g.geometry]
    arr = shapely.coverage_simplify(geoms, tolerance)
    out = []
    for geom in arr:
        parts = [p for p in shapely.get_parts(geom) if p.geom_type in ("Polygon", "MultiPolygon") and not p.is_empty]
        out.append(shapely.set_precision(shapely.union_all(parts), 0.00001) if parts else geom)
    return out


def clipped_to_land(geoms: list, province_id: str) -> list:
    """Intersect each division with the province's own land outline (the app's canada_provinces.geojson): the published divisions include coastal waters
    (Hudson Bay, the Northumberland Strait, the Arctic Ocean), which would otherwise be drawn as land."""
    feats = json.loads((DATA / "canada_provinces.geojson").read_text(encoding="utf-8"))["features"]
    land = shapely.make_valid(shapely.geometry.shape(next(f for f in feats if f["id"] == province_id)["geometry"])).buffer(0.002)
    out = []
    for geom in geoms:
        clipped = shapely.intersection(geom, land)
        parts = [p for p in shapely.get_parts(clipped) if p.geom_type in ("Polygon", "MultiPolygon") and not p.is_empty]
        out.append(shapely.union_all(parts) if parts else geom)
    return out


def members(rep: str) -> dict[str, dict]:
    objs = requests.get(REPRESENT.format(set=rep), headers=HEADERS, timeout=120).json()["objects"]
    return {norm(o["district_name"]): {"name": o["name"], "party": (o.get("party_name") or "").strip()} for o in objs}


def build(key: str) -> None:
    cfg = CONFIG[key]
    g = boundaries(key)
    if len(g) != cfg["expect"]:
        raise RuntimeError(f"{key}: {len(g)} ridings, expected {cfg['expect']}; keeping the existing files")
    sitting = members(cfg["rep"])
    unmatched = [n for n in g["name"] if norm(n) not in sitting]
    print(f"{key}: {len(g)} ridings, {len(sitting)} sitting members, no member for: {unmatched}", flush=True)

    party_of = {}                                  # Represent party name -> party index
    for i, (names, *_rest) in enumerate(cfg["parties"]):
        for n in names:
            party_of[n] = i
    articles = [p[3] for p in cfg["parties"]]
    colors = party_colours(articles) if articles else {}
    leaders = {p[4]: p[5] for p in cfg["parties"]}
    photos = leader_photos(leaders, photo_dir=ROOT / "app" / "static" / "images" / f"leg_{key}_leaders", url_prefix=f"/static/images/leg_{key}_leaders") if leaders else {}

    counts = [0] * len(cfg["parties"])
    independents = 0
    features = []
    geoms = simplified(g, 0.004 if key == "canada_nwt" else 0.0015)
    geoms = clipped_to_land(geoms, cfg["provId"])
    for row, geom in zip(g.itertuples(), geoms):
        m = sitting.get(norm(row.name))
        props = {"id": row.id, "name": row.name, "kind": "Electoral district" if key != "canada_manitoba" else "Electoral division", "seats": 1,
                 "incumbent": None, "party": None, "color": NEUTRAL}
        if m:
            props["incumbent"] = m["name"]
            if key == "canada_nwt":
                props["party"] = "Non-partisan"
            elif m["party"] in party_of:
                i = party_of[m["party"]]
                counts[i] += 1
                props["party"] = cfg["parties"][i][1]
                props["color"] = colors.get(cfg["parties"][i][3], NEUTRAL)
            else:
                independents += 1
                props["party"] = m["party"] or "Independent"
                props["color"] = INDEPENDENT_COLOR
        features.append({"type": "Feature", "id": row.id, "properties": props, "geometry": mapping(geom)})
    atomic_write_json(DATA / f"leg_{key}_units.geojson", {"type": "FeatureCollection", "features": features})

    vacant = sum(1 for f in features if not f["properties"]["incumbent"])
    rows = []
    for i, (names, name, abbr, article, ltitle, lname, note) in enumerate(cfg["parties"]):
        rows.append({"name": name, "abbr": abbr, "article": article, "color": colors.get(article, NEUTRAL), "leader": lname, "leaderNote": note,
                     "photo": photos.get(ltitle), "outgoingSeats": counts[i]})
    if cfg["parties"] and independents:
        rows.append({"name": "Independent", "abbr": None, "article": None, "color": INDEPENDENT_COLOR, "leader": None, "leaderNote": None, "photo": None, "outgoingSeats": independents})
    atomic_write_json(DATA / f"leg_{key}_parties.json", {
        "sourceUrl": "https://en.wikipedia.org/wiki/" + cfg["article"].replace(" ", "_"), "sourceTitle": cfg["article"],
        "membersSource": f"https://represent.opennorth.ca/representatives/{cfg['rep']}/", "seatsForElection": cfg["expect"], "vacant": vacant, "parties": rows})
    print(f"{key}: seats {[(r['name'], r['outgoingSeats']) for r in rows]}, vacant {vacant}", flush=True)


if __name__ == "__main__":
    for k in (sys.argv[1:] or list(CONFIG)):
        try:
            build(k)
        except Exception as exc:
            print(f"{k}: FAILED {exc}", flush=True)
