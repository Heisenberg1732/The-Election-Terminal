"""Builds app/static/data/leg_<key>_units.geojson: the first-level administrative units used as the map of an upcoming national legislative election
(Mexico, United Arab Emirates, Greece, Montenegro, Fiji, Papua New Guinea, Angola, Lesotho; Finland has its own builder with real electoral districts).

IMPORTANT -- what these units are: administrative geography taken from OpenStreetMap (admin_level relations via Overpass; ODbL), clipped to the
country's land outline (geoBoundaries gbOpen ADM0, itself OpenStreetMap-derived). They are NAVIGATION / REFERENCE units, not electoral districts: the
legislative election manifest (app/static/data/legislative_manifest.json) says, per country, what is actually elected and where seats are allocated.
Nothing here is presented as a seat-allocating district unless the manifest says so. Each feature carries {id, name, kind}; the id is the unit's
ISO 3166-2 code when OSM has one, else its OSM relation id. The build aborts unless the expected unit count is found.

Usage: python -m ingestion.build_legislature_units [key ...]     (all eight when no key is given)
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import requests
import shapely
from shapely.geometry import mapping, shape

from ingestion.atomic_write import atomic_write_json
from ingestion.build_bulgaria_geometry import clockwise, relation_polygon

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
CACHE = ROOT / "data" / "leg_osm"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
OVERPASS = "https://overpass-api.de/api/interpreter"

# key -> ISO 3166-1 alpha-2 (Overpass), alpha-3 (geoBoundaries), admin_level, expected count, kind label, name suffixes to drop, simplify tolerance (deg)
CONFIG = {
    "mexico": dict(iso2="MX", iso3="MEX", level="4", expect=32, kind="State", simplify=0.01),
    "uae": dict(iso2="AE", iso3="ARE", level="4", expect=7, kind="Emirate", drop=[" Emirate"], simplify=0.004),
    "greece": dict(iso2="GR", iso3="GRC", level="5", expect=13, kind="Region", simplify=0.004),
    "montenegro": dict(iso2="ME", iso3="MNE", level="6", expect=25, kind="Municipality", drop=[" Municipality", " Capital City"], simplify=0.002),
    "fiji": dict(iso2="FJ", iso3="FJI", level="4", expect=5, kind="Division", simplify=0.004),
    "png": dict(iso2="PG", iso3="PNG", level="4", expect=22, kind="Province", simplify=0.01),
    "lesotho": dict(iso2="LS", iso3="LSO", level="5", expect=10, kind="District", drop=[" District"], simplify=0.004),
    # South Korea 2028: the 17 first-level units (8 provinces, 6 metropolitan cities, Seoul, Sejong, Jeju) from geoBoundaries gbOpen ADM1
    "south_korea": dict(iso3="KOR", expect=17, kind="Province or metropolitan city", simplify=0.003, source="geoboundaries", adm="ADM1"),
    # Upcoming PRESIDENTIAL elections (same builder, files named pres_<key>_units.geojson)
    "burundi": dict(prefix="pres", iso2="BI", iso3="BDI", level="4", expect=18, kind="Former province", drop=[" Province"], simplify=0.004, post="burundi"),
    "kyrgyzstan": dict(prefix="pres", iso2="KG", iso3="KGZ", level="4", expect=9, kind="Oblast", drop=[" Region"], simplify=0.01, post="kyrgyzstan"),
    "timor": dict(prefix="pres", iso2="TL", iso3="TLS", level="4", expect=14, kind="Municipality", simplify=0.003),
    # COMBINED presidential + parliamentary countries (files com_<key>_units.geojson); iso_filter drops foreign relations OSM nests inside the area
    "kenya": dict(prefix="com", iso2="KE", iso3="KEN", level="4", expect=47, kind="County", drop=[" County"], iso_filter="KE-", simplify=0.006),
    "argentina": dict(prefix="com", iso2="AR", iso3="ARG", level="4", expect=24, kind="Province", drop=[" Province"], iso_filter="AR-", simplify=0.02),
    "guatemala": dict(prefix="com", iso2="GT", iso3="GTM", level="4", expect=22, kind="Department", drop=[" Department"], iso_filter="GT-", simplify=0.004),
    "libya": dict(prefix="com", iso2="LY", iso3="LBY", level="4", expect=None, kind="District", iso_filter="LY-", simplify=0.02),
    "southsudan": dict(prefix="pres", iso3="SSD", expect=None, kind="State", simplify=0.01, source="geoboundaries", adm="ADM1"),
    "palestine": dict(prefix="com", iso3="PSE", expect=16, kind="Governorate", simplify=0.004, source="geoboundaries", adm="ADM2"),
}


def overpass(query: str) -> dict:
    for attempt in range(12):
        try:
            resp = requests.post(OVERPASS, data={"data": query}, headers=HEADERS, timeout=900)
            if resp.status_code == 200 and resp.text.startswith("{"):
                return resp.json()
        except requests.RequestException:
            pass
        time.sleep(15 * (attempt + 1))
    raise RuntimeError("Overpass did not answer; keeping the existing geometry file")


def cached_elements(key: str, cfg: dict) -> list[dict]:
    path = CACHE / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["elements"]
    query = (f'[out:json][timeout:800];area["ISO3166-1"="{cfg["iso2"]}"]["admin_level"="2"]->.a;'
             f'rel(area.a)["boundary"="administrative"]["admin_level"="{cfg["level"]}"];out geom;')
    data = overpass(query)
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data["elements"]


def land_outline(cfg: dict):
    path = CACHE / f"land_{cfg['iso3']}.geojson"
    if not path.exists():
        meta = requests.get(f"https://www.geoboundaries.org/api/current/gbOpen/{cfg['iso3']}/ADM0/", headers=HEADERS, timeout=120).json()
        body = requests.get(meta["gjDownloadURL"], headers=HEADERS, timeout=600)
        body.raise_for_status()
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body.content)
    geoms = [shape(f["geometry"]) for f in json.loads(path.read_text(encoding="utf-8"))["features"]]
    return shapely.union_all(geoms).simplify(0.0005, preserve_topology=True).buffer(0)


def polygons_only(geom):
    parts = [g for g in shapely.get_parts(geom) if g.geom_type in ("Polygon", "MultiPolygon")]
    return shapely.union_all(parts) if parts else None


def clean_name(tags: dict, drop: list[str]) -> str:
    name = tags.get("name:en") or tags.get("int_name") or tags.get("name", "")
    for suffix in drop:
        name = name.replace(suffix, "")
    return name.strip()


def burundi_post(features: list[dict]) -> None:
    """OpenStreetMap still carries Burundi's 18 FORMER provinces (2015-2025); since 2025 the country has 5 (Buhumuza, Bujumbura, Burunga, Butanyerera,
    Gitega) and three former provinces are split between them. The 5 cannot be drawn exactly from these polygons, so the former provinces stay as the units
    and each carries a crosswalk note to the current province(s), read from Wikipedia's "Provinces of Burundi" table (the law's territorial correspondence)."""
    from ingestion.load_wikipedia_polls import fetch_wikitext
    text = fetch_wikitext("Provinces of Burundi") or ""
    start = text.find("=== Current provinces")
    table = text[start: text.find("=== Former provinces", start)]
    rows = re.split(r"^\|-\s*$", table, flags=re.M)[1:]
    crosswalk: dict[str, list[tuple[str, bool]]] = {}
    for row in rows:
        cells = [c.strip() for c in re.split(r"^\|", row, flags=re.M)[1:]]
        if len(cells) < 5:
            continue
        current = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", cells[0]).strip()
        for part in re.split(r",\s*(?:and\s+)?|\s+and\s+", cells[4]):
            m = re.search(r"\[\[([A-Za-z ]+?) Province(?:\|[^\]]*)?\]\]", part)
            if m:
                partly = bool(re.search(r"parts? of|communes? in|minus|zone of", part))
                crosswalk.setdefault(m.group(1).strip(), []).append((current, partly))
    for f in features:
        name = f["properties"]["name"].replace(" Rural", "").replace(" Mairie", "")
        key = f["properties"]["name"]
        hits = crosswalk.get(key) or crosswalk.get(name) or crosswalk.get(key.replace("Bujumbura Rural", "Bujumbura Rural")) or []
        if not hits:
            hits = crosswalk.get(key + " Mairie", [])
        where = sorted({c for c, _p in hits})
        f["properties"]["note"] = (
            f"Former province (2015–2025); now in {' / '.join(where)} province" + ("s" if len(where) > 1 else "") if where
            else "Former province (2015–2025); current province not found in the source table")


def kyrgyzstan_post(features: list[dict]) -> None:
    for f in features:
        if f["properties"]["name"].endswith(" City"):
            f["properties"]["kind"] = "City (reports separately from the oblasts)"


POST = {"burundi": burundi_post, "kyrgyzstan": kyrgyzstan_post}


def geoboundaries_items(cfg: dict) -> list[tuple[str, str, object, str]]:
    """ADM1 units from geoBoundaries gbOpen (OpenStreetMap/CGAZ-derived) for a country OpenStreetMap carries no clean first-level relations for.
    Reference geometry only -- no claim about sovereignty or control is made by drawing it."""
    path = CACHE / f"adm_{cfg["iso3"]}_{cfg.get("adm", "ADM1")}.geojson"
    if not path.exists():
        meta = requests.get(f"https://www.geoboundaries.org/api/current/gbOpen/{cfg["iso3"]}/{cfg.get("adm", "ADM1")}/", headers=HEADERS, timeout=120).json()
        body = requests.get(meta["gjDownloadURL"], headers=HEADERS, timeout=600)
        body.raise_for_status()
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body.content)
    out = []
    for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
        p = f["properties"]
        out.append((p.get("shapeISO") or p.get("shapeID"), p.get("shapeName", ""), shape(f["geometry"]).buffer(0), ""))
    return out


def build(key: str) -> None:
    cfg = CONFIG[key]
    items = []
    for rel in ([] if cfg.get("source") == "geoboundaries" else cached_elements(key, cfg)):
        poly = relation_polygon(rel)
        if poly is None or poly.is_empty:
            continue
        tags = rel.get("tags", {})
        if cfg.get("iso_filter") and not tags.get("ISO3166-2", "").startswith(cfg["iso_filter"]):
            continue
        uid = tags.get("ISO3166-2") or f"osm{rel['id']}"
        items.append((uid, clean_name(tags, cfg.get("drop", [])), poly, tags.get("name") or ""))
    if cfg.get("source") == "geoboundaries":
        items = geoboundaries_items(cfg)
    if cfg["expect"] is not None and len(items) != cfg["expect"]:
        raise RuntimeError(f"{key}: expected {cfg['expect']} units, found {len(items)}")
    items.sort(key=lambda t: t[1])
    outline = land_outline(cfg)
    clipped = []
    for uid, name, poly, _local in items:
        geom = polygons_only(poly.intersection(outline))
        if geom is None:
            raise RuntimeError(f"{key}: {name} has no land after clipping")
        clipped.append(geom)
    simplified = list(shapely.coverage_simplify(clipped, cfg["simplify"]))
    features = []
    for (uid, name, _p, _l), geom in zip(items, simplified):
        geom = clockwise(shapely.set_precision(geom, 1e-4))
        assert geom.is_valid, name
        features.append({"type": "Feature", "id": uid, "properties": {"id": uid, "name": name, "kind": cfg["kind"]}, "geometry": mapping(geom)})
    for f, (_u, _n, _p, local) in zip(features, items):
        if local and local != f["properties"]["name"]:
            f["properties"]["nameLocal"] = local            # native-script name, kept as a display/search alias (never a join key)
    POST.get(cfg.get("post"), lambda feats: None)(features)
    out = DATA / f"{cfg.get('prefix', 'leg')}_{key}_units.geojson"
    atomic_write_json(out, {"type": "FeatureCollection", "features": features})
    print(f"{key}: wrote {len(features)} {cfg['kind']} units, {out.stat().st_size // 1024} KB", flush=True)


if __name__ == "__main__":
    for k in (sys.argv[1:] or list(CONFIG)):
        try:
            build(k)
        except Exception as exc:   # one country failing must not stop the others
            print(f"{k}: FAILED {exc}", flush=True)
