"""Prepare exact House district/county geometry before serving map requests.

Run after boundary preparation or changes: python -m ingestion.prepare_district_clips
No candidates, results or database rows are changed.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from app.geo.load_boundaries import counties_clipped_to_district, _CLIPPED_COUNTIES_CACHE

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--states', nargs='*')
    args = parser.parse_args()
    with sqlite3.connect(f'file:{ROOT / "data/election.db"}?mode=ro', uri=True) as db:
        targets = [(s, d, False) for d, s in db.execute('select fips,state_fips from districts where geometry_geojson is not null')]
        targets += [(s, d, True) for d, s in db.execute('select fips,state_fips from districts_2024 where geometry_geojson is not null')]
    targets = [t for t in targets if t[0] != '02' and (not args.states or t[0] in args.states)]
    priority = {'48':0,'51':1,'06':2,'26':3,'12':4,'39':5}
    targets.sort(key=lambda t: (t[2], priority.get(t[0],6),t[0],t[1]))
    failures = []
    for index,(state,district,old) in enumerate(targets):
        try:
            frame = counties_clipped_to_district(state,district,old)
            print(json.dumps({'completed':index+1,'total':len(targets),'state':state,'district':district,'historical':old,'units':len(frame)}),flush=True)
        except Exception as exc:
            failures.append({'state':state,'district':district,'historical':old,'error':str(exc)})
            print(json.dumps(failures[-1]),flush=True)
        # Disk files are the deployment artifact; this maintenance job should
        # not retain every state's decoded polygons in RAM.
        _CLIPPED_COUNTIES_CACHE.clear()
    print(json.dumps({'prepared':len(targets)-len(failures),'failed':failures}),flush=True)
    if failures:raise SystemExit(1)


if __name__=='__main__':
    main()
