"""Warm all installed international/legislative display derivatives offline.

No source geography, election properties or database rows are changed. The
server uses the same content-addressed cache for every map and election year.
Run before deployment to keep expensive geometry work off the first click:
    python -m ingestion.prepare_map_geometry
"""
from __future__ import annotations

import json
from pathlib import Path
import time

from app.geo.display_geometry import prepared_file
from app.services import data_generations

ROOT = Path(__file__).resolve().parents[1]


def main():
    root = ROOT / 'app/static/data'
    report = []
    for source in sorted(root.rglob('*.geojson')):
        relative = source.relative_to(root)
        if any(part.startswith('.') for part in relative.parts) or relative.parts[0] == 'navigation':
            continue
        active = data_generations.default_store().resolve(relative.as_posix())
        path = active[0] if active else source
        start = time.perf_counter()
        prepared = prepared_file(path)
        report.append({'map': relative.as_posix(), 'repaired': prepared is not None,
                       'seconds': round(time.perf_counter() - start, 3)})
        print(f'{relative.as_posix()}: {"stitched" if prepared else "unchanged"} ({report[-1]["seconds"]}s)', flush=True)
    target = ROOT / 'output/audits/border_gaps_2026-11-11/static_preparation.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2))
    print(f'Prepared {len(report)} maps; {sum(r["repaired"] for r in report)} display derivatives. Sources untouched.', flush=True)


if __name__ == '__main__':
    main()
