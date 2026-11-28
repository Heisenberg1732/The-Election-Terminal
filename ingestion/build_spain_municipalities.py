"""Builds app/static/data/spain_municipalities/<NN>.geojson: the municipalities (municipios) of each Spanish province, for the drill-down from a Congress/Senate constituency.

Spain publishes election results down to the municipality (and, in the Interior Ministry's downloads, to the polling-station level), so a constituency opens into its municipalities.
Boundaries: Eurostat GISCO's Local Administrative Units (LAU 2023, 1:1 million generalised) -- 8,131 Spanish municipalities, whose LAU_ID is the INE municipality code (province code +
three digits). That code is the key a results feed will use, so it is each feature's `id`. One file per province (the two-digit INE province code), loaded only when a constituency is opened.

Each municipality carries:
  id            INE municipality code (e.g. "28079" Madrid);
  name          GISCO's name for it;
  population    2023 population (GISCO);
  provinceId    the id of its Congress constituency in spain_provinces.geojson;
  senateId      the id of its Senate constituency in spain_senate_constituencies.geojson: the province's own for most provinces, the island's for Illes Balears, Las Palmas and Santa Cruz de
                Tenerife (found by which island shape the municipality's representative point lies in, falling back to the nearest island).

Usage: python -m ingestion.build_spain_municipalities [path-to-a-downloaded-LAU_RG_01M_2023_4326.geojson]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import requests
from shapely.geometry import mapping, shape

LAU_URL = "https://gisco-services.ec.europa.eu/distribution/v2/lau/geojson/LAU_RG_01M_2023_4326.geojson"
SIMPLIFY_TOLERANCE_DEG = 0.0008
COORD_DECIMALS = 5
SPLIT_PROVINCES = {"07", "35", "38"}                       # Illes Balears, Las Palmas, Santa Cruz de Tenerife: their Senate constituencies are islands
EXPECTED_MUNICIPALITIES = 8131

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_DIR = STATIC_DATA_DIR / "spain_municipalities"


def _round(coords):
    if isinstance(coords[0], (int, float)):
        return [round(coords[0], COORD_DECIMALS), round(coords[1], COORD_DECIMALS)]
    return [_round(c) for c in coords]


def load_lau(path: str | None) -> list[dict]:
    if path:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    else:
        print("Downloading Eurostat GISCO LAU 2023 (about 127 MB)...")
        resp = requests.get(LAU_URL, timeout=600)
        resp.raise_for_status()
        data = json.loads(resp.content.decode("utf-8"))
    return [f for f in data["features"] if f["properties"].get("CNTR_CODE") == "ES"]


def build(features: list[dict]) -> dict[str, list[dict]]:
    if len(features) != EXPECTED_MUNICIPALITIES:
        raise RuntimeError(f"expected {EXPECTED_MUNICIPALITIES} Spanish municipalities, found {len(features)}")
    provinces = json.loads((STATIC_DATA_DIR / "spain_provinces.geojson").read_text(encoding="utf-8"))["features"]
    province_id = {f["id"][4:6]: f["id"] for f in provinces}              # IGN code 34CCPP00000: the two digits after the community are the INE province code
    islands = [(f["id"], shape(f["geometry"])) for f in json.loads((STATIC_DATA_DIR / "spain_senate_constituencies.geojson").read_text(encoding="utf-8"))["features"]
               if f["properties"]["kind"] == "island"]
    by_province: dict[str, list[dict]] = {}
    for f in features:
        props = f["properties"]
        code = props["LAU_ID"]
        prov = code[:2]
        geom = shape(f["geometry"]).simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True)
        if prov not in province_id:
            raise RuntimeError(f"municipality {code} belongs to unknown province {prov}")
        senate_id = province_id[prov]
        if prov in SPLIT_PROVINCES:
            point = geom.representative_point()
            senate_id = next((sid for sid, island in islands if island.contains(point)), None) or min(islands, key=lambda i: i[1].distance(point))[0]
        pop = props.get("POP_2023")
        by_province.setdefault(prov, []).append({
            "type": "Feature", "id": code,
            "properties": {"id": code, "name": props["LAU_NAME"], "population": int(pop) if pop is not None else None, "provinceId": province_id[prov], "senateId": senate_id},
            "geometry": {"type": mapping(geom)["type"], "coordinates": _round(mapping(geom)["coordinates"])},
        })
    return by_province


def main() -> None:
    features = load_lau(sys.argv[1] if len(sys.argv) > 1 else None)
    by_province = build(features)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for prov, feats in sorted(by_province.items()):
        (OUT_DIR / f"{prov}.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    total = sum(len(v) for v in by_province.values())
    print(f"Wrote {len(by_province)} province files, {total} municipalities")


if __name__ == "__main__":
    main()
