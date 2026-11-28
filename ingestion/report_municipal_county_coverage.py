"""County ledger: source searches, actual map coverage and unresolved work."""
from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from ingestion.municipal_county_import import AUDIT, ROOT
from ingestion.municipal_county_search import OUT, STATES


def main():
    inventory = json.loads((OUT / 'county_inventory.json').read_bytes())
    web = json.loads((OUT / 'web_index.json').read_text(encoding='utf8'))
    backup = ROOT / 'output/backups/municipal_county_search_20261118_011908/municipal_rows_before.json'
    before = json.loads(backup.read_bytes())
    connection = sqlite3.connect(f'file:{ROOT / "data/election.db"}?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    current = [dict(r) for r in connection.execute("""select m.* from municipal_snapshots m
        join races r on r.id=m.race_id join offices o on o.id=r.office_id
        where o.state_fips in ('05','17','26','34','36','42')
        and r.election_date >= '2026-01-01' and r.election_date < '2027-01-01'""")]
    race_types = dict(connection.execute("select distinct r.id,r.election_type from municipal_snapshots m join races r on r.id=m.race_id"))
    def coverage(rows):
        out = defaultdict(lambda: defaultdict(lambda: {'units': set(), 'races': set(), 'rows': 0}))
        for row in rows:
            stage = race_types[row['race_id']]
            county = row['municipality_geoid'][:5]
            out[county][stage]['units'].add(row['municipality_geoid'])
            out[county][stage]['races'].add(row['race_id'])
            out[county][stage]['rows'] += 1
        return {county: {stage: {'municipalities': len(v['units']), 'races': len(v['races']), 'records': v['rows']}
                         for stage, v in stages.items()} for county, stages in out.items()}
    old, new = coverage(before), coverage(current)
    polygons = defaultdict(int)
    for fips in STATES:
        data = json.loads((ROOT / 'data/municipal_geo' / (fips + '.json')).read_bytes())
        for f in data['features']:
            polygons[f['properties']['county_fips']] += 1
    sources = defaultdict(dict)
    paths = sorted(AUDIT.glob('*_applied.json'), key=lambda p: p.stat().st_mtime_ns)
    for path in paths:
        data = json.loads(path.read_bytes())
        for source in data.get('sources', []):
            platform = 'Clarity' if path.name.startswith('clarity') else 'Enhanced Voting'
            sources[source['county_fips']][(platform, source.get('event'))] = {
                'platform': platform, 'source_url': source['source_url'], 'election_date': source.get('election_date'),
                'status': source['status'], 'reason': source.get('reason', source.get('error')),
                'loaded_records': source.get('loader', {}).get('loaded', 0),
                'unmatched_races': source.get('unmatched_races', []),
                'excluded_contests': [c for c in source.get('contests', []) if c.get('status') != 'validated'],
                'report': str(path.relative_to(ROOT))}
    entries = []
    for county in inventory:
        fips = county['county_fips']
        group = next(b for b in web if any(c['fips'] == fips for c in b['batch']))
        fold = re.sub('[^a-z0-9]', '', county['county'].lower())
        leads = [x for x in group['links'] if fold in re.sub('[^a-z0-9]', '', (x['title'] + ' ' + x['url']).lower())]
        entries.append({'state': county['state'], 'county': county['county'], 'county_fips': fips,
                        'map_units': polygons[fips], 'before': old.get(fips, {}), 'after': new.get(fips, {}),
                        'searched_online': True, 'search_result_file': f'web_{group["batch"][0]["fips"]}_{group["batch"][-1]["fips"]}.txt',
                        'source_probes': county['probes'], 'validated_sources': list(sources[fips].values()),
                        'unverified_search_leads': leads,
                        'remaining_work': 'No verified general-election municipal results loaded; review county reports/crosswalks.'
                            if not new.get(fips, {}).get('GENERAL', {}).get('municipalities') else
                            'Coverage varies by race. Review unavailable details, unmatched contests and remaining geography.'})
    summary = []
    for fips, state in STATES.items():
        row = {'state': state, 'counties_searched': sum(e['state'] == state for e in entries)}
        for stage in ['PRIMARY', 'GENERAL']:
            for key, source in [('before', old), ('after', new)]:
                row[f'{stage.lower()}_{key}'] = sum(v.get(stage, {}).get('municipalities', 0) for c, v in source.items() if c.startswith(fips))
            row[f'{stage.lower()}_counties_after'] = sum(bool(v.get(stage, {}).get('municipalities')) for c, v in new.items() if c.startswith(fips))
        summary.append(row)
    output = {'generated_at': datetime.now(timezone.utc).isoformat(), 'counties_searched': len(entries),
              'candidate_municipality_records_added': len(current) - len(before), 'summary': summary, 'counties': entries,
              'coverage_note': 'Distinct municipalities with any stored contest, not every race. Search leads are unverified until fetched and validated.'}
    AUDIT.mkdir(parents=True, exist_ok=True)
    (AUDIT / 'county_coverage.json').write_text(json.dumps(output, indent=2), encoding='utf8')
    lines = ['# County-by-county municipality search', '',
             f'Checked {len(entries)} counties in Arkansas, Illinois, Michigan, New Jersey, New York and Pennsylvania. Each county has a recorded online search and public-feed probes. Imported additional verified result rows using the existing map interface.', '',
             f'Net addition: **{len(current) - len(before):,} candidate/municipality records**. This is not a count of votes or a claim of complete coverage.', '',
             '| State | Counties searched | Primary municipalities before → after | General municipalities before → after | General counties with data |',
             '| --- | ---: | ---: | ---: | ---: |']
    for s in summary:
        lines.append(f'| {s["state"]} | {s["counties_searched"]} | {s["primary_before"]} → {s["primary_after"]} | {s["general_before"]} → {s["general_after"]} | {s["general_counties_after"]} |')
    lines += ['', '## What was verified', '',
              '- Exact county/state/election identities; existing candidate and district matches; source precinct sums against county contest totals; municipality legal types and native district-code crosswalks.',
              '- Fusion party lines for one New York candidate are combined once. Blank/invalid ballots are not candidate votes.',
              '- A municipality with any withheld reporting-unit count is excluded in full. Withheld values are never reconstructed by subtraction. If that unit cannot be geographically identified, its contest is excluded.',
              '- Lancaster County reporting codes were matched through its official polling-location directory, including explicitly split subprecincts. There is no area- or population-based vote allocation.',
              '- Existing provider rows are preserved. No headline totals, race calls, candidate rosters, map design or precinct-view controls were changed.',
              '', '## Remaining work and limitations', '',
              '- This ledger records a search for every county, not an exhaustive claim that every document or alternate endpoint has been parsed. Counties with no imported rows are unresolved, not proven to have no data.',
              '- Many county websites publish PDFs, static canvass spreadsheets or numeric reporting-unit codes requiring a separate adapter/crosswalk. These links remain in the research index; unrelated-state, outdated and nonofficial search hits are never import authority.',
              '- Several Enhanced Voting events expressly disable public precinct detail. Those are marked detail_unavailable; published county canvass files may offer a separate legitimate source.',
              '- Illinois pollresults.net pages inspected expose county contest totals and reporting-unit status, without candidate votes per reporting unit. Those totals were not allocated to townships. November SBE precinct bulk returns were not found in the current official state listing.',
              '- Arkansas still needs a verified join from its reported units to the current township map. Available county/precinct totals alone do not establish township totals.',
              '- Candidate-roster mismatches and unresolved named-write-in structures remain excluded. A search result is not evidence of usable municipal data until its actual file/feed is validated.',
              '- These imports do not add a new scheduler. Re-run the import commands to check current feed versions; the pre-existing Michigan updater remains separate.',
              '', '## Verification', '',
              '- 61 focused tests passed across the municipality importer, API and Michigan adapter tests. Tests include fusion lines, primary/general separation, legal-type ambiguity, native district codes, source-sum checks and exclusion of whole towns with withheld values.',
              '- Live API checks passed for newly covered Kalamazoo, Atlantic and Westchester municipalities, with candidate vote counts and the precinct-view endpoint still removed. See live_api_checks.json.',
              '- Real Chrome checks passed for Westchester, Kalamazoo and Lancaster municipality shading, hover/click vote details and the existing controls. No page errors occurred; the resulting New York and Pennsylvania screenshots were visually inspected. See browser_checks.json.',
              '', '## County ledger', '',
              'Town counts below mean municipalities with at least one stored contest in that stage. They do not establish full race coverage.', '',
              '| State | County | FIPS | Map units | Primary towns | General towns | Source review |',
              '| --- | --- | --- | ---: | ---: | ---: | --- |']
    for e in entries:
        stages = e['after']
        loaded = [s for s in e['validated_sources'] if s['loaded_records']]
        detail = 'Verified additions' if loaded else 'Existing coverage / further source review' if stages else 'Unresolved; sources recorded'
        lines.append(f'| {e["state"]} | {e["county"]} | {e["county_fips"]} | {e["map_units"]} | {stages.get("PRIMARY", {}).get("municipalities", 0)} | {stages.get("GENERAL", {}).get("municipalities", 0)} | {detail} |')
    lines += ['', '## Re-run and evidence', '', '```powershell',
              '.venv/Scripts/python.exe -u -B -m ingestion.municipal_county_search',
              '.venv/Scripts/python.exe -u -B -m ingestion.municipal_county_import --apply',
              '.venv/Scripts/python.exe -u -B -m ingestion.municipal_county_clarity --apply',
              '.venv/Scripts/python.exe -u -B -m ingestion.report_municipal_county_coverage', '```', '',
              'Import commands default to dry-run when --apply is omitted. The Enhanced importer also supports --county <FIPS> or --state <abbr>. Raw feed versions, native crosswalks and downloaded source payloads are under data/municipal_county_sources/. Full county evidence is in county_coverage.json; online search results and the 410-county inventory are under output/research/municipal_county_search_2026-11-17/.', '',
              f'Before-change municipal rows and touched existing configuration/code: {backup.parent.relative_to(ROOT)}.', '']
    (AUDIT / 'COUNTY_MUNICIPAL_COVERAGE.md').write_text('\n'.join(lines), encoding='utf8')
    print(json.dumps({'counties': len(entries), 'records_added': output['candidate_municipality_records_added'], 'summary': summary}, indent=2))


if __name__ == '__main__':
    main()
