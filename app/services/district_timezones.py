"""Persistent, source-fingerprinted district timezone membership for map loads."""
import hashlib
import json
from pathlib import Path
import tempfile

from shapely import from_geojson

from app.geo import timezone_boundary as tz
from app.models.election import County, District, District2024, State

CACHE_ROOT = Path(__file__).resolve().parents[2] / "data/boundaries/district_timezones"
_CACHE = {}


def zones_for_state(db, state_fips: str, district_ids, use_2024: bool = False) -> dict[str, set[str]]:
    """Use exact stored boundaries; cache no close times, statuses or votes.

    A state-wide batch avoids a geometry query and conversion per district.
    Both county geometry/timezone and district geometry changes invalidate it.
    """
    state = db.get(State, state_fips)
    candidates = tz.STATE_TIMEZONES.get(state.abbr, []) if state else []
    if len(candidates) < 2:
        return {key: set(candidates) for key in district_ids}
    model = District2024 if use_2024 else District
    districts = db.query(model.fips, model.geometry_geojson).filter(model.state_fips == state_fips, model.geometry_geojson.isnot(None)).order_by(model.fips).all()
    counties = db.query(County.fips, County.timezone, County.geometry_geojson).filter(
        County.state_fips == state_fips, County.timezone.isnot(None), County.geometry_geojson.isnot(None)).order_by(County.fips).all()
    digest = hashlib.sha256(json.dumps(["district-zones-v1", candidates, tz._MIN_REAL_OVERLAP_FRACTION]).encode())
    for row in [*districts, *counties]:
        for value in row:
            digest.update(value.encode() + b"\0")
    signature = digest.hexdigest()
    key = (state_fips, use_2024)
    cached = _CACHE.get(key)
    if cached and cached[0] == signature:
        return cached[1]
    path = CACHE_ROOT / f"{state_fips}-{'2024' if use_2024 else 'current'}.json"
    result = None
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        mapping = saved["zones"]
        if saved["signature"] == signature and set(mapping) == {r.fips for r in districts} and all(isinstance(v, list) and set(v).issubset(candidates) for v in mapping.values()):
            result = {fips: set(zones) for fips, zones in mapping.items()}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if result is None:
        county_shapes = [(row.timezone, from_geojson(row.geometry_geojson).geoms[0]) for row in counties]
        result = {row.fips: tz._zones_for_geometry(from_geojson(row.geometry_geojson).geoms[0], county_shapes, candidates) for row in districts}
        staged = None
        try:
            CACHE_ROOT.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CACHE_ROOT, suffix=".tmp", delete=False) as stream:
                staged = Path(stream.name)
                json.dump({"signature": signature, "zones": {k: sorted(v) for k, v in result.items()}}, stream)
            staged.replace(path)
        except OSError:
            pass
        finally:
            if staged is not None:
                try:
                    staged.unlink(missing_ok=True)
                except OSError:
                    pass
    _CACHE[key] = signature, result
    for fips, zones in result.items():
        tz._DISTRICT_ZONES_CACHE[(state_fips, fips, use_2024)] = zones
    return result
