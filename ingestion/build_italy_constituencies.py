"""Builds app/static/data/italy_constituencies.geojson: Italy's 147 Chamber of Deputies single-member
constituencies (collegi uninominali), simplified for the web.

Source: ISTAT "Basi geografiche dei collegi elettorali" (https://www.istat.it/notizia/le-basi-geografiche-dei-nuovi-collegi-elettorali-2/),
the official boundaries set by D.Lgs. 177/2020 for the reduced 400-seat Chamber and used in the 2022 election.
Each feature's id is ISTAT's constituency code (CU20_COD, e.g. 10101 = Piemonte 1, district U01).
The next election is not yet called and the electoral law or boundaries may change before it is; if so, re-run
this builder against the new ISTAT release. The shapefile zip is cached under data/it_src/collegi/.

Usage: python -m ingestion.build_italy_constituencies
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

import geopandas as gpd
import requests
from shapely.geometry import MultiPolygon, mapping
from shapely.geometry.polygon import orient

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "italy_constituencies.geojson"
SRC_DIR = ROOT / "data" / "it_src" / "collegi"
ZIP = SRC_DIR / "c.zip"
URL = "https://www.istat.it/storage/Basi%20Geografiche%202022/Collegi_Elettorali_BasiGeografiche.zip"
LAYER = "Collegi_Elettorali_BasiGeografiche/CAMERA_CollegiUNINOMINALI_2020/CAMERA_CollegiUNINOMINALI_2020"

REGION_NAMES = {
    "Trentino-Alto Adige/Südtirol": "Trentino-Alto Adige", "Valle d'Aosta/Vallée d'Aoste": "Aosta Valley",
    "Piemonte": "Piedmont", "Lombardia": "Lombardy", "Toscana": "Tuscany", "Sardegna": "Sardinia",
    "Sicilia": "Sicily", "Puglia": "Apulia",
}


def display(den: str) -> tuple[str, str]:
    """('Piemonte 1 - U01') -> ('Piedmont 1 — District 1', 'Piedmont'). The electoral circoscrizione's own number is kept."""
    m = re.match(r"^(.*?)(?: (\d+))? - U0*(\d+)$", den.strip())
    if not m:
        return den, den
    region = {k.lower(): v for k, v in REGION_NAMES.items()}.get(m.group(1).lower(), m.group(1))
    circ = f" {m.group(2)}" if m.group(2) else ""
    return f"{region}{circ} — District {m.group(3)}", region


def build(gdf: gpd.GeoDataFrame) -> dict:
    gdf = gdf.to_crs(4326)
    features = []
    for _, row in gdf.iterrows():
        geom = row.geometry.simplify(0.003, preserve_topology=True)
        polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
        geom = MultiPolygon([orient(g, sign=-1.0) for g in polys])   # clockwise exteriors for d3
        code = str(int(row["CU20_COD"]))
        name, region = display(row["CU20_DEN"])
        features.append({"type": "Feature", "id": code, "properties": {
            "id": code, "name": name, "region": region, "population": int(row["POP_2011"])}, "geometry": mapping(geom)})
    if len(features) != 147:
        raise RuntimeError(f"expected 147 Chamber constituencies, got {len(features)}")
    features.sort(key=lambda f: f["id"])
    return {"type": "FeatureCollection", "features": features}


def main() -> None:
    shp = SRC_DIR / f"{LAYER}.shp"
    if not shp.exists():
        if not ZIP.exists():
            SRC_DIR.mkdir(parents=True, exist_ok=True)
            r = requests.get(URL, timeout=600, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            ZIP.write_bytes(r.content)
        with zipfile.ZipFile(ZIP) as z:
            for n in z.namelist():
                if n.startswith(LAYER):
                    z.extract(n, SRC_DIR)
    atomic_write_json(OUT, build(gpd.read_file(shp)))
    print(f"Wrote italy_constituencies.geojson ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
