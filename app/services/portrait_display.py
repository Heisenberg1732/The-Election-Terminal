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


def resolve(manifest, overrides, review):
    rejected={r['path']:PLACEHOLDER for r in review.get('replacementQueue',[]) if r.get('decision')=='replace' and isinstance(r.get('path'),str)}
    # A reviewed replacement supersedes the old photo's rejection. Framing
    # alone never upgrades a rejected pose (the staging job excludes it).
    upgrades={**rejected,**overrides,**manifest.get('upgrades',{})}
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
    return resolve(load(),read(ROOT/'ingestion/portrait_display_overrides.json'),read(ROOT/'ingestion/international_portrait_review.json'))
