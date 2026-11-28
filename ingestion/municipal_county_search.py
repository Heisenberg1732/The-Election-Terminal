"""County-by-county public-feed discovery; failed probes are NOT data-absence claims.

python -m ingestion.municipal_county_search
Writes a reproducible county inventory without modifying election results.
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx

from ingestion.clarity_municipal import norm
from ingestion.inventory_clarity_counties import slugs

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output/research/municipal_county_search_2026-11-17'
STATES = {'05': 'AR', '17': 'IL', '26': 'MI', '34': 'NJ', '36': 'NY', '42': 'PA'}
HEADERS = {'User-Agent': 'Mozilla/5.0'}


def english(value):
    if isinstance(value, str):
        return value
    return next((v['text'] for v in value or [] if v.get('languageId') == 'en'), '')


def probe_county(item):
    fips, name, abbr, known = item
    row = {'county_fips': fips, 'county': name, 'state': abbr, 'checked_at': datetime.now(timezone.utc).isoformat(),
           'sources': [], 'probes': [], 'status': 'needs_official_page_review'}
    raw_name = re.sub(r'\s+County$', '', name)
    with httpx.Client(timeout=10, follow_redirects=True, headers=HEADERS) as client:
        jurisdiction = re.sub(r'[^a-z0-9]+', '-', raw_name.lower()).strip('-') + '-county-' + abbr.lower()
        url = 'https://app.enhancedvoting.com/results/public/api/jurisdictions/' + jurisdiction
        try:
            response = client.get(url)
            row['probes'].append({'url': url, 'status': response.status_code})
            if response.status_code == 200:
                data = response.json()
                printed = norm(english(data.get('name'))).removesuffix(' county')
                if data.get('id') and printed == norm(raw_name) and data.get('shortName') == jurisdiction:
                    events = [e for e in data.get('elections', []) if str(e.get('electionDate', '')).startswith('2026-')]
                    row['sources'].append({'platform': 'enhanced', 'jurisdiction': jurisdiction, 'name': english(data['name']),
                        'authority_url': data.get('bannerLinkUrl'), 'url': url,
                        'events': [{'id': e['publicElectionId'], 'date': e['electionDate'], 'name': english(e['name'])} for e in events]})
                    (OUT / f'{fips}_enhanced.json').write_text(json.dumps(data), encoding='utf8')
        except (httpx.HTTPError, ValueError) as exc:
            row['probes'].append({'url': url, 'error': str(exc)[:140]})
        candidates = list(dict.fromkeys([known] + slugs(name))) if known else slugs(name)
        for slug in candidates[:2]:
            url = f'https://results.enr.clarityelections.com/{abbr}/{slug}/elections.json'
            try:
                response = client.get(url)
                row['probes'].append({'url': url, 'status': response.status_code})
                if response.status_code != 200:
                    continue
                data = response.json()
                if not isinstance(data, list):
                    continue
                events = [e for e in data if '2026' in str(e.get('Date', ''))]
                row['sources'].append({'platform': 'clarity', 'slug': slug, 'url': url,
                    'events': [{'id': str(e['EID']), 'date': e['Date'], 'name': e['ElectionName']} for e in events]})
                (OUT / f'{fips}_clarity.json').write_text(json.dumps(data), encoding='utf8')
                break
            except (httpx.HTTPError, ValueError) as exc:
                row['probes'].append({'url': url, 'error': str(exc)[:140]})
    if any(s['events'] for s in row['sources']):
        row['status'] = '2026_public_feed_found_detail_unverified'
    return row


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    inventory = json.loads((ROOT / 'data/municipal_sources_inventory.json').read_bytes())
    known = {x['county_fips']: x.get('slug') for x in inventory}
    with sqlite3.connect(f'file:{ROOT / "data/election.db"}?mode=ro', uri=True) as db:
        counties = db.execute("select fips,name,state_fips from counties where state_fips in ('05','17','26','34','36','42') order by state_fips,name").fetchall()
    jobs = [(fips, name, STATES[state], known.get(fips)) for fips, name, state in counties]
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for result in pool.map(probe_county, jobs):
            results.append(result)
            if len(results) % 25 == 0:
                (OUT / 'county_inventory.json').write_text(json.dumps(results, indent=2), encoding='utf8')
                print('checked', len(results), 'of', len(jobs), flush=True)
    (OUT / 'county_inventory.json').write_text(json.dumps(results, indent=2), encoding='utf8')
    print('counties', len(results), 'statuses', dict(Counter(r['status'] for r in results)))
    for state in STATES.values():
        print(state, [(r['county'], [(s['platform'], len(s['events'])) for s in r['sources'] if s['events']])
                      for r in results if r['state'] == state and any(s['events'] for s in r['sources'])])


if __name__ == '__main__':
    main()
