"""Derived display geometry cache; stored election boundaries stay untouched."""
import hashlib
import json
from pathlib import Path
import tempfile

from shapely import from_geojson, to_geojson

from app.geo.display_geometry import simplify_coverage

CACHE_ROOT = Path(__file__).resolve().parents[2] / "data/boundaries/district_overviews"
VERSION = "overview-v2-shared-borders-0.0003-5"


def _round(coords):
    if isinstance(coords[0], (int, float)):
        return [round(c, 5) for c in coords]
    return [_round(c) for c in coords]


def geometry_texts(state_fips: str, use_2024: bool, rows) -> dict[str, str]:
    """Cache by every source byte, not timestamps; tolerate read-only disks.

    Rows contain (district FIPS, stored FeatureCollection text). All geometry
    used for actual clipping and counts remains in the original DB rows.
    """
    rows = sorted(rows, key=lambda row: row[0])
    digest = hashlib.sha256(VERSION.encode())
    for fips, source in rows:
        digest.update(fips.encode() + b"\0" + source.encode() + b"\0")
    signature = digest.hexdigest()
    path = CACHE_ROOT / f"{state_fips}-{'2024' if use_2024 else 'current'}.json"
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        texts = cached["geometries"]
        if cached["signature"] == signature and isinstance(texts, dict) and set(texts) == {r[0] for r in rows} and all(isinstance(v, str) for v in texts.values()):
            return texts
    except (OSError, ValueError, KeyError, TypeError):
        pass
    texts = {}
    boundaries = simplify_coverage([from_geojson(source).geoms[0] for _, source in rows], 0.0003)
    for (fips, source), boundary in zip(rows, boundaries):
        geometry = json.loads(to_geojson(boundary))
        geometry["coordinates"] = _round(geometry["coordinates"])
        texts[fips] = json.dumps(geometry, separators=(",", ":"))
    staged = None
    try:
        CACHE_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CACHE_ROOT, suffix=".tmp", delete=False) as stream:
            staged = Path(stream.name)
            json.dump({"signature": signature, "geometries": texts}, stream, separators=(",", ":"))
        staged.replace(path)
    except OSError:
        pass  # generation still works when a deployment cannot persist caches
    finally:
        if staged is not None:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass
    return texts
