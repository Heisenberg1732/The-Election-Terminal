"""Build content-addressed navigation boundaries from already installed geography.

Read-only SQLite access. No election results/calls/candidates are published here.
The source geometry remains unchanged; display coordinates use existing 5-place
rounding and the same House overview simplification as the normal map endpoint.
"""
from __future__ import annotations

import hashlib
import gzip
import json
import re
from pathlib import Path
import sqlite3

from shapely import from_geojson, to_geojson

from app.geo.display_geometry import prepare_collection, simplify_coverage
from app.services.district_overview import geometry_texts
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'app/static/data/navigation'


def rounded(coords):
    if not coords:
        return coords
    if isinstance(coords[0], (int, float)):
        return [round(c, 5) for c in coords]
    return [rounded(c) for c in coords]


def publish(key, features):
    def round_geometry(geometry):
        if 'coordinates' in geometry:
            geometry['coordinates'] = rounded(geometry['coordinates'])
        for child in geometry.get('geometries', []):
            round_geometry(child)
    for f in features:
        if f.get('geometry'):
            round_geometry(f['geometry'])
    return publish_document(key, prepare_collection({'type': 'FeatureCollection', 'features': features}), '.geojson', len(features))


def publish_document(key, document, extension, units):
    body = json.dumps(document, separators=(',', ':')).encode()
    digest = hashlib.sha256(body).hexdigest()[:16]
    filename = key.replace(':', '_') + '.' + digest + extension
    target = OUT / filename
    if not target.exists():
        temporary = target.with_suffix('.tmp')
        temporary.write_bytes(body)
        temporary.replace(target)
    compressed = target.with_suffix(target.suffix + '.gz')
    if not compressed.exists():
        temporary = compressed.with_suffix('.tmp')
        temporary.write_bytes(gzip.compress(body, compresslevel=4, mtime=0))
        temporary.replace(compressed)
    return {'url': '/static/data/navigation/' + filename, 'units': units, 'bytes': len(body)}


def publish_municipal_state(state_fips):
    """Add one state's prepared boundaries without rebuilding other maps."""
    if not re.fullmatch(r'[0-9]{2}', state_fips):
        raise ValueError('Expected a state FIPS code')
    manifest_path = OUT / 'manifest.json'
    if not manifest_path.is_file():
        raise ValueError('Prepare the base navigation manifest first')
    paths = sorted((ROOT / 'data/municipal_geo').glob(state_fips + '*.json'))
    paths = [p for p in paths if p.stem == state_fips or p.stem.startswith(state_fips + '_')]
    if not paths:
        raise ValueError('Municipal boundaries are not built')
    added = {}
    for path in paths:
        data = json.loads(path.read_bytes())
        features = [{**f, 'properties': {k: v for k, v in f['properties'].items()
                     if k in ('fips', 'name', 'county_fips', 'county_name', 'kind')}} for f in data['features']]
        key = 'municipal:' + path.stem
        added[key] = publish(key, features)
    manifest = json.loads(manifest_path.read_bytes())
    manifest['assets'].update(added)
    atomic_write_json(manifest_path, manifest)
    return added


def build(db_path=None):
    OUT.mkdir(parents=True, exist_ok=True)
    assets = {}
    with sqlite3.connect(f'file:{Path(db_path or ROOT / "data/election.db").as_posix()}?mode=ro', uri=True, timeout=30) as db:
        db.row_factory = sqlite3.Row
        states = [r[0] for r in db.execute('select fips from states order by fips')]
        for fips in states:
            if fips == '02':
                rows = db.execute('select district_number as fips, name, geometry_geojson from alaska_house_districts').fetchall()
            else:
                rows = db.execute('select fips,name,geometry_geojson from counties where state_fips=? order by fips', (fips,)).fetchall()
            # The established House overview tolerance is below a pixel at
            # statewide scale. Keep exact source boundaries in the DB for
            # spatial joins, detail views and result aggregation.
            rows = [r for r in rows if r['geometry_geojson']]
            boundaries = simplify_coverage([from_geojson(r['geometry_geojson']).geoms[0] for r in rows], 0.0003)
            features = [{'type': 'Feature', 'geometry': json.loads(to_geojson(boundary)),
                         'properties': {'fips': r['fips'], 'name': r['name'], 'has_results': False}}
                        for r, boundary in zip(rows, boundaries)]
            if features:
                assets[f'counties:{fips}'] = publish(f'counties:{fips}', features)
            rows = db.execute('select fips, district_number,name,is_at_large,cook_pvi,geometry_geojson from districts where state_fips=? order by fips', (fips,)).fetchall()
            texts = geometry_texts(fips, False, [(r['fips'], r['geometry_geojson']) for r in rows if r['geometry_geojson']]) if rows else {}
            features = [{'type': 'Feature', 'geometry': json.loads(texts[r['fips']]),
                         'properties': {k: r[k] for k in ('fips', 'district_number', 'name', 'is_at_large', 'cook_pvi')}}
                        for r in rows if r['fips'] in texts]
            if features:
                assets[f'house:{fips}'] = publish(f'house:{fips}', features)
    for path in sorted((ROOT / 'app/static/data/legislative').glob('*.geojson')):
        features = json.loads(path.read_text(encoding='utf-8'))['features']
        clean = [{'type': 'Feature', 'id': f['id'], 'geometry': f['geometry'],
                  'properties': {k: v for k, v in f['properties'].items() if k in ('id', 'name', 'district', 'district_id', 'fips', 'state_fips')}} for f in features]
        fips, chamber = path.stem.split('_', 1)
        assets[f'legislature:{fips}:{chamber}'] = publish(f'legislature:{fips}:{chamber}', clean)
    municipal_dir = ROOT / 'data/municipal_geo'
    for path in sorted(municipal_dir.glob('*.json')):
        collection = json.loads(path.read_bytes())
        # Keep the installed GEOIDs, names and clipped district boundaries.
        # Population and votes remain in the current data endpoints.
        if collection.get('type') != 'FeatureCollection':
            continue
        features = [{**f, 'properties': {k: v for k, v in f['properties'].items() if k in ('fips', 'name', 'county_fips', 'county_name', 'kind')}} for f in collection['features']]
        assets['municipal:' + path.stem] = publish('municipal:' + path.stem, features)
    chambers = {}
    if (ROOT / 'app/static/data/legislative/manifest.json').exists():
        # Reuse the same pure metadata builder as the existing endpoint,
        # including unicameral, multi-member and NH floterial distinctions.
        from app.api.routes_state_legislative import _manifest, legislature_chambers
        chambers = {state['fips']: legislature_chambers(state['fips'], 2026) for state in _manifest()['states']}
    bundles = {}
    for family in ('counties', 'house', 'legislature'):
        maps = {key: json.loads((OUT / asset['url'].rsplit('/', 1)[1]).read_bytes())
                for key, asset in assets.items() if key.startswith(family + ':')}
        bundles[family] = publish_document(family + '_bundle', maps, '.json', len(maps))
    manifest = {'schema': 1, 'houseYear': 2026, 'source': 'Installed Census boundaries; display overview-v1-0.0003-5', 'assets': assets, 'chambers': chambers, 'bundles': bundles}
    atomic_write_json(OUT / 'manifest.json', manifest)
    print(f'Prepared {len(assets)} geography assets ({sum(v["bytes"] for v in assets.values()) / 1e6:.1f} MB); no vote data changed.', flush=True)
    return manifest


if __name__ == '__main__':
    build()
