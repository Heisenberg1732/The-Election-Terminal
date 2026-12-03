"""Resolve reviewed photo replacements once, including legacy upgrade chains."""
import json
from pathlib import Path

from ingestion.portrait_manifest import load, _canonical_by_name

ROOT=Path(__file__).resolve().parents[2]
PLACEHOLDER='/static/images/portraits/placeholder.svg'


def read(path):
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):
        return {}


def resolve(manifest, overrides, review, sources=None):
    approved={}
    for row in (sources or {}).get('portraits',[]):
        path=manifest.get('people',{}).get(row.get('qid'),{}).get('canonical')
        asset=manifest.get('assets',{}).get(path,{})
        if path and asset.get('status')=='approved' and row.get('approvedDerivativeSha256')==asset.get('sha256'):
            for old in row.get('previousPaths',[]):
                approved[old]=path
    targets=set(approved.values())
    rejected={}
    # Old background-removal upgrades may still point at the same rejected
    # candid photo. Follow and hold those derivatives too; only a separately
    # reviewed replacement is allowed to release the source.
    for row in review.get('replacementQueue',[]):
        if row.get('decision')!='replace':
            continue
        path=row.get('path');seen=set()
        while isinstance(path,str) and path not in seen and path not in targets:
            seen.add(path)
            if path in approved:
                break
            rejected[path]=PLACEHOLDER
            path=manifest.get('upgrades',{}).get(path)
    upgrades={**manifest.get('upgrades',{}),**overrides,**rejected,**approved}
    def final(path):
        seen=set()
        while path in upgrades and upgrades[path]!=path:
            if path in seen:
                return PLACEHOLDER
            seen.add(path)
            path=upgrades[path]
        return path
    return {'upgrades':{path:final(path) for path in upgrades},
            'names':{name:final(path) for name,path in _canonical_by_name(manifest).items()}}


def display():
    return resolve(load(),read(ROOT/'ingestion/portrait_display_overrides.json'),
                   read(ROOT/'ingestion/international_portrait_review.json'),read(ROOT/'ingestion/international_portrait_sources.json'))
