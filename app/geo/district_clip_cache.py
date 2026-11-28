"""Exact district/county intersections persisted across server restarts.

Only locally computed geography is stored, never election results. The cache is
optional: missing, corrupt or unwritable files fall back to the existing clip.
"""
from __future__ import annotations

from concurrent.futures import Future
import hashlib
import json
from pathlib import Path
import re
from threading import Lock

import geopandas as gpd
from shapely.errors import ShapelyError

ROOT = Path(__file__).resolve().parents[2]
CACHE_ROOT = ROOT / 'data/boundaries/district_clips'
_pending: dict[tuple, Future] = {}
_lock = Lock()


def source_token(source_root: Path, state: str) -> str:
    """Fingerprint boundary inputs and the code that derives the exact clip."""
    entries = []
    names = ['cb_us_cd119_500k', 'cb_us_cd118_500k', 'cb_us_county_500k', 'cb_us_cousub_500k',
             f'tl_{state}_cousub', f'cd_override_{state}', f'cd_override_{state}.geojson',
             'ne_10m_land', 'noaa_cusp_N40W075', 'ri_areawater_combined.gpkg']
    for name in names:
        path = source_root / name
        files = sorted(p for p in path.rglob('*') if p.is_file()) if path.is_dir() else [path]
        for file in files:
            try:
                stat = file.stat()
                entries.append((str(file.relative_to(source_root)), stat.st_size, stat.st_mtime_ns))
            except OSError:
                entries.append((name, 'missing'))
    for name in ['load_boundaries.py', 'display_geometry.py', 'district_clip_cache.py']:
        entries.append((name, hashlib.sha256((ROOT/'app/geo'/name).read_bytes()).hexdigest()))
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()


def _read(path: Path, token: str, state: str):
    try:
        body = json.loads(path.read_text(encoding='utf-8'))
        if body.get('source_token') != token or body.get('type') != 'FeatureCollection':
            return None
        features = body['features']
        if not features or any(not isinstance(f.get('properties', {}).get('GEOID'), str)
            or not f['properties']['GEOID'].startswith(state)
            or not isinstance(f['properties'].get('DISPLAY_NAME'), str)
            or not f.get('geometry') for f in features):
            return None
        return gpd.GeoDataFrame.from_features(features, crs='EPSG:4326')
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ShapelyError):
        return None


def load_or_build(state: str, district: str, old: bool, source_root: Path, build):
    if not re.fullmatch(r'\d{2}', state) or not re.fullmatch(r'\d{4}', district) or not district.startswith(state):
        raise ValueError('Invalid district cache identity')
    key = (str(CACHE_ROOT), state, district, bool(old))
    with _lock:
        pending = _pending.get(key)
        owner = pending is None
        if owner:
            pending = Future()
            _pending[key] = pending
    if not owner:
        return pending.result()
    try:
        token = source_token(source_root, state)
        path = CACHE_ROOT / f'{district}-{int(old)}.json'
        result = _read(path, token, state)
        if result is None:
            result = build()
            # A first build may download a missing source; record its final token.
            token = source_token(source_root, state)
            try:
                from ingestion.atomic_write import atomic_write_json
                body = json.loads(result.to_json(drop_id=True))
                body['source_token'] = token
                atomic_write_json(path, body)
            except (OSError, ValueError, TypeError):
                pass
        pending.set_result(result)
        return result
    except BaseException as exc:
        pending.set_exception(exc)
        raise
    finally:
        with _lock:
            _pending.pop(key, None)
