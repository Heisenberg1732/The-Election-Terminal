"""County Clarity imports, excluding entire towns with withheld source counts.

No security restrictions are bypassed and no withheld value is inferred.
Unmatched named-write-in rosters remain excluded. Run with --apply to load.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
from datetime import datetime

import httpx

from ingestion import municipal_county_import as common
from ingestion import municipal_expansion as expansion
from ingestion.clarity_municipal import fetch_event, event_kind, is_write_in, HEADERS
from ingestion.municipal_county_search import STATES, OUT as DISCOVERY


def source_jobs(state=None):
    inventory = json.loads((DISCOVERY / 'county_inventory.json').read_bytes())
    old = json.loads((common.ROOT / 'data/municipal_sources_inventory.json').read_bytes())
    for entry in old:
        match = next((c for c in inventory if c['county_fips'] == entry['county_fips']), None)
        if match and entry.get('slug') and entry.get('elections'):
            match['sources'].append({'platform': 'clarity', 'slug': entry['slug'], 'events': [
                {'id': str(e['eid']), 'name': e['name'], 'date': e['date']} for e in entry['elections']]})
    directory = json.loads((common.ROOT / 'ingestion/municipal_results_sources_2026.json').read_bytes())
    for c in directory['states']['NJ']['counties']:
        match = re.search(r'/NJ/([^/]+)/(\d+)/', c.get('officialGeneralEntrypoint', '') + '/')
        if match:
            county = next(x for x in inventory if x['county_fips'] == c['countyFips'])
            county['sources'].append({'platform': 'clarity', 'slug': match[1], 'events': [
                {'id': match[2], 'name': '2026 General Election', 'date': '11/3/2026 12:00:00 AM'}]})
    existing = json.loads((common.ROOT / 'data/michigan_municipal_sources.json').read_bytes())
    for s in existing['sources']:
        match = re.search(r'/MI/([^/]+)/(\d+)/', s['source_url'])
        if not match:
            continue
        county = next(x for x in inventory if x['county_fips'] == s['county_fips'])
        county['sources'].append({'platform': 'clarity', 'slug': match[1], 'events': [
            {'id': match[2], 'name': f'2026 {s["kind"]} Election',
             'date': datetime.fromisoformat(s['election_date']).strftime('%m/%d/%Y')}]})
    jobs = {}
    for county in inventory:
        if state and county['state'] != state:
            continue
        for source in county['sources']:
            if source['platform'] != 'clarity':
                continue
            for event in source['events']:
                stage = event_kind(event['name'])
                if stage not in {'GENERAL', 'PRIMARY'} or '2026' not in event['date']:
                    continue
                jobs[(county['county_fips'], event['id'])] = (county, source, event, stage)
    return list(jobs.values())


def fetch(job):
    county, source, event, stage = job
    url = f'https://results.enr.clarityelections.com/{county["state"]}/{source["slug"]}/{event["id"]}/'
    info = {'county_fips': county['county_fips'], 'county': county['county'], 'state': county['state'],
            'event': event['id'], 'source_url': url, 'stage': stage, 'contests': []}
    try:
        info['election_date'] = datetime.strptime(event['date'].split()[0], '%m/%d/%Y').date().isoformat()
        with httpx.Client(timeout=25, follow_redirects=True, headers=HEADERS) as client:
            summary, details = fetch_event(client, county['state'], source['slug'], event['id'])
        folder = common.CACHE / county['county_fips'] / ('clarity_' + event['id'])
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'source.json').write_text(json.dumps([summary, details]), encoding='utf8')
        seen = set()
        for item in summary:
            if not common.contest_scope(item['C']):
                continue
            fingerprint = (item['C'], tuple(item['CH']), tuple(item['V']))
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            detail = details.get(item['K'])
            if not detail or len(detail['P']) != len(detail['V']):
                continue
            choices = [{'name': name, 'party': (item.get('P') or [''] * len(item['CH']))[i] or '',
                        'write_in': is_write_in(name) or expansion.norm(name) in {'personal choice', 'scattering'}}
                       for i, name in enumerate(item['CH'])]
            if stage == 'PRIMARY' and not any(c['party'] for c in choices):
                party = re.search(r'\b(DEM|REP|DEMOCRATIC|REPUBLICAN)\b', item['C'], re.I)
                if party:
                    for choice in choices:
                        choice['party'] = expansion.party_key(party[1])
            totals = [expansion.vote_integer(v) for v in item['V']]
            precincts, withheld = [], []
            for label, values in zip(detail['P'], detail['V']):
                if len(values) != len(totals):
                    raise ValueError('Candidate vector width differs from summary')
                if any(str(v).lower() == 'protected' for v in values):
                    withheld.append(label)
                    continue
                precincts.append((label, [expansion.vote_integer(v) for v in values]))
            reporting = min(1, int(item['PR']) / int(item['TP'])) if int(item.get('TP') or 0) else 0
            info['contests'].append({'title': item['C'], 'choices': choices, 'totals': totals,
                                     'precincts': precincts, 'withheld': withheld, 'progress': reporting})
        info['status'] = 'fetched'
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        info.update(status='failed', error=f'{type(exc).__name__}: {exc}'[:250])
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--state', choices=STATES.values())
    args = parser.parse_args()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        sources = list(pool.map(fetch, source_jobs(args.state)))
    from app.db import SessionLocal
    reports = []
    for source in sources:
        report = {k: v for k, v in source.items() if k != 'contests'}
        report['contests'] = []
        reports.append(report)
        if source['status'] != 'fetched':
            print(source['county'], source['status'], source.get('error'), flush=True)
            continue
        with SessionLocal() as db:
            matcher = expansion.RaceMatcher(db, source['county_fips'][:2], datetime.fromisoformat(source['election_date']).date())
            geography = common.CountyMunicipalities(source['county_fips'][:2])
            rows = []
            claimed = set()
            for contest in source['contests']:
                scope = common.contest_scope(contest['title'])
                race, columns = common.candidate_columns(matcher, scope, source['stage'], contest['choices'])
                if not race:
                    report.setdefault('unmatched_races', []).append(contest['title'])
                    continue
                if race.id in claimed:
                    raise ValueError('Different source contests resolve to the same race')
                claimed.add(race.id)
                name = f'{source["state"]} {source["county"]} {source["election_date"]} verified Clarity municipal returns'
                added, detail = common.municipal_rows(race.id, columns, contest, geography, source['county_fips'], name, source['source_url'])
                rows.extend(added)
                report['contests'].append({'race_id': race.id, 'title': contest['title'],
                                           'withheld_reporting_units': len(contest['withheld']), **detail})
            expansion.load_verified(db, rows, report, args.apply)
        print(source['state'], source['county'], source['stage'], report['loader']['loaded'], flush=True)
    common.AUDIT.mkdir(parents=True, exist_ok=True)
    path = common.AUDIT / f'clarity_{args.state or "all"}_{"applied" if args.apply else "dry_run"}.json'
    path.write_text(json.dumps({'sources': reports, 'applied': args.apply}, indent=2), encoding='utf8')
    print('Report', path)


if __name__ == '__main__':
    main()
