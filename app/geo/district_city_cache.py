"""Cache district city selections, never election results or ORM instances.

The key includes the actual district geometry and every place field used in
selection/display, so redistricting or corrected city data invalidates it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path
from threading import Lock

from app.geo.load_places import places_in_district, select_top_places

CACHE_DIR = Path(__file__).resolve().parents[2] / "data/places/district_selection"
_LOCKS = [Lock() for _ in range(32)]
_RESPONSE_LOCKS = [Lock() for _ in range(32)]


def _roster(places):
    return [dict(fips=p.fips, name=p.name, lat=p.lat, lon=p.lon,
                   population=p.population, is_capital=bool(p.is_capital))
              for p in sorted(places, key=lambda p: p.fips)]


def _read(path, signature):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and payload.get("signature") == signature and isinstance(payload.get("places"), list):
            return payload["places"]
    except (OSError, ValueError):
        pass
    return None


def _save(path, signature, rows):
    tmp = None
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=CACHE_DIR,
                                         suffix=".tmp", delete=False) as stream:
            tmp = stream.name
            json.dump(dict(signature=signature, places=rows), stream)
        os.replace(tmp, path)
    except OSError:
        logging.getLogger(__name__).warning("Unable to cache district city selection", exc_info=True)
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def _source_stamp(state_fips):
    from app.geo import load_boundaries, load_places
    from app.services import city_cluster_service

    root = load_boundaries.DATA_DIR
    files = [Path(module.__file__) for module in (load_boundaries, load_places, city_cluster_service)]
    files.extend([Path(__file__), Path(__file__).resolve().parents[1] / "api/routes_map.py"])
    for name in ("cb_us_cd119_500k", "cb_us_county_500k", "cb_us_place_500k",
                 f"cd_override_{state_fips}", f"cd_override_{state_fips}.geojson", "ne_10m_land",
                 "noaa_cusp_N40W075", "ri_areawater_combined.gpkg"):
        path = root / name
        files.extend(sorted(path.rglob("*")) if path.is_dir() else [path])
    metadata = [(str(path), path.stat().st_size, path.stat().st_mtime_ns)
                for path in files if path.is_file()]
    return hashlib.sha256(json.dumps(metadata).encode()).hexdigest()


def district_response(places, state_fips, district_fips, limit, use_2024, build):
    """Reuse a validated response before decoding/clipping district geometry.

    Original geometry validation still runs on a miss. Boundary/place file or
    processing-code changes, including new downloads, invalidate the response.
    """
    roster = _roster(places)

    def signature():
        return hashlib.sha256(json.dumps(["district-response-v1", state_fips, district_fips,
            limit, use_2024, _source_stamp(state_fips), roster], sort_keys=True).encode()).hexdigest()

    stamp = signature()
    with _RESPONSE_LOCKS[int(stamp[:2], 16) % len(_RESPONSE_LOCKS)]:
        cached = _read(CACHE_DIR / f"response-{stamp}.json", stamp)
        if cached is not None:
            return cached
        rows = build()
        stamp = signature()  # the first geometry read may have downloaded source files
        _save(CACHE_DIR / f"response-{stamp}.json", stamp, rows)
        return rows


def selected_places(places, geometry, state_fips: str, limit: int) -> list[dict]:
    roster = _roster(places)
    digest = hashlib.sha256(b"district-city-selection-v1")
    digest.update(geometry.wkb)
    digest.update(_source_stamp(state_fips).encode())
    digest.update(json.dumps([state_fips, limit, roster], sort_keys=True).encode())
    signature = digest.hexdigest()
    path = CACHE_DIR / f"{signature}.json"
    with _LOCKS[int(signature[:2], 16) % len(_LOCKS)]:
        cached = _read(path, signature)
        if cached is not None:
            return cached
        members = places_in_district(places, geometry, state_fips)
        pins = {p.fips: (lat, lon) for p, lat, lon in members}
        selected = select_top_places([p for p, _, _ in members], limit)
        rows = [dict(fips=p.fips, name=p.name, lat=pins[p.fips][0], lon=pins[p.fips][1],
                     population=p.population, is_capital=bool(p.is_capital)) for p in selected]
        _save(path, signature, rows)
        return rows
