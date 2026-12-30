"""Validated county public returns -> existing municipality maps.

Uses the county inventory produced by municipal_county_search. Default is
dry-run; --apply writes one validated source at a time. No new races,
candidate rosters, county totals or race calls are created.
"""
from __future__ import annotations

import argparse
import copy
import concurrent.futures
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from app.models.election import OfficeType
from ingestion import municipal_expansion as expansion
from ingestion.clarity_municipal import is_write_in, norm
from ingestion.michigan_municipal import BOARD_QUALIFIERS, enhanced_contest, english, office_scope
from ingestion.municipal_county_search import OUT as DISCOVERY

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / 'data/municipal_county_sources'
AUDIT = ROOT / 'output/audits/municipal_county_search_2026-11-17'


class CountyMunicipalities(expansion.MunicipalityIndex):
    def __init__(self, state):
        super().__init__(state)
        path = CACHE / 'municipality_crosswalks.json'
        self.crosswalks = json.loads(path.read_bytes()) if path.exists() else {}
        for county, crosswalk in self.crosswalks.items():
            if not crosswalk.get('source_url'):
                raise ValueError('A reporting-unit crosswalk needs official evidence')
            for gid in crosswalk['units'].values():
                if gid not in self.features or self.features[gid]['properties']['county_fips'] != county:
                    # This importer can be constructing a different state.
                    if county.startswith(state):
                        raise ValueError('Crosswalk geography belongs to another county')

    def resolve(self, county, name, kind=None):
        if county.startswith('36'):
            # County returns explicitly distinguish T/own and C/ity;
            # these are legal-type labels, not initials guessed by similarity.
            name = re.sub(r'^T/', 'Town ', name, flags=re.I)
            name = re.sub(r'^C/', 'City ', name, flags=re.I)
        crosswalk = self.crosswalks.get(county)
        if crosswalk:
            code = re.match(r'^(\d{4})(?:-\d+)?(?:\s+|$)', name)
            if code:
                return crosswalk['units'].get(code[1])
        return super().resolve(county, name, kind)


def contest_scope(title):
    text = norm(title)
    if 'secretary state' in text:
        return OfficeType.SECRETARY_OF_STATE, None
    if text.startswith('lieutenant governor'):
        return OfficeType.LIEUTENANT_GOVERNOR, None
    district = re.search(r'(?:district|dist)\s*0*(\d+)', text) or re.search(r'\b(\d+)(?:st|nd|rd|th)\b', text)
    if district:
        if 'senator' in text and ('general assembly' in text or 'state legislature' in text):
            return OfficeType.STATE_LEG_UPPER, district[1]
        if 'assembly' in text or 'representative general assembly' in text:
            return OfficeType.STATE_LEG_LOWER, district[1]
    if re.search(r'^comptroller\b|^state comptroller\b', text):
        return OfficeType.OTHER_STATEWIDE, 'comptroller'
    if re.search(r'^treasurer\b|^state treasurer\b', text):
        return OfficeType.OTHER_STATEWIDE, 'treasurer'
    scope = office_scope(title)
    if scope:
        return scope
    if district and ('member congress' in text or 'house representatives' in text):
        return OfficeType.HOUSE, district[1]
    return None


def candidate_columns(matcher, scope, stage, choices):
    """Fusion lines share one candidate identity but retain separate vote columns."""
    office, district = scope
    if office == OfficeType.BALLOT_MEASURE:
        eligible = copy.copy(matcher)
        eligible.races = []
        for r in matcher.races:
            number = re.search(r'proposal\s+(?:(?:2026|26)\s+)?(\d+)\b', norm(r.office.district or r.office.title))
            if number and number[1] == district:
                eligible.races.append(r)
        matcher = eligible
    groups = defaultdict(list)
    cleaned = {}
    for i, c in enumerate(choices):
        if c.get('write_in') or is_write_in(c['name']):
            continue
        name = c['name']
        if c.get('party'):
            name = re.sub(r'^' + re.escape(c['party']) + r'\s+', '', name, flags=re.I)
        if office == OfficeType.GOVERNOR:
            name = re.split(r'\s+(?:&|and)\s+', name, flags=re.I)[0]
        cleaned[i] = name
        groups[tuple(expansion.person(name))].append(i)
    names = {indices[0]: cleaned[indices[0]] for indices in groups.values()}
    parties = {expansion.party_key(c.get('party') or '') for c in choices if c.get('party') and not c.get('write_in')}
    party = next(iter(parties)) if len(parties) == 1 else None
    # A qualifier names the office in words; it is checked against the race title, not used as a district number.
    qualifiers = {'comptroller', 'treasurer'} | BOARD_QUALIFIERS
    race, mapping = matcher.match(office, None if district in qualifiers or office == OfficeType.BALLOT_MEASURE else district,
                                  stage, party, names, ticket=office == OfficeType.GOVERNOR)
    if race and district in qualifiers and district not in norm(race.office.title):
        return None, {}
    if not race or any(c.withdrawn for c in mapping.values()):
        return None, {}
    columns = {candidate.id: next(indices for indices in groups.values() if indices[0] == first)
               for first, candidate in mapping.items()}
    return race, columns


def municipal_rows(race_id, columns, contest, geography, county, source_name, source_url):
    """Input has already reconciled every precinct to the county summary."""
    count = len(contest['totals'])
    if any(len(v) != count for _, v in contest['precincts']):
        raise ValueError('Reporting-unit vector width differs from summary')
    totals = [sum(v[i] for _, v in contest['precincts']) for i in range(count)]
    withheld = contest.get('withheld', [])
    if (not withheld and totals != contest['totals']) or any(a > b for a, b in zip(totals, contest['totals'])):
        raise ValueError('Reporting units do not reconcile to county summary')
    if any(v < 0 for _, vector in contest['precincts'] for v in vector):
        raise ValueError('Negative source vote count')
    if len({p for p, _ in contest['precincts']}) != len(contest['precincts']):
        raise ValueError('Duplicate reporting-unit names')
    units = defaultdict(lambda: [0] * count)
    unknown = []
    for label, votes in contest['precincts']:
        geoid = geography.resolve(county, label)
        if geoid is None:
            if any(votes):
                unknown.append({'label': label, 'votes': sum(votes)})
            continue
        units[geoid] = [a + b for a, b in zip(units[geoid], votes)]
    if sum(v['votes'] for v in unknown) > .005 * max(1, sum(totals)):
        return [], {'status': 'unassigned_votes', 'unassigned': unknown}
    incomplete = set()
    for label in withheld:
        geoid = geography.resolve(county, label)
        if geoid is None:
            return [], {'status': 'unassigned_withheld_unit', 'label': label}
        incomplete.add(geoid)
    for item in unknown:
        text = norm(item['label']).replace(' ', '')
        incomplete |= {gid for gid, bare, _ in geography.items[county]
                       if len(bare) >= 3 and text.startswith(bare.replace(' ', ''))}
    rows = []
    for gid, vector in units.items():
        if gid in incomplete:
            continue
        votes = {cid: sum(vector[i] for i in indices) for cid, indices in columns.items()}
        # An unrepresented/write-in choice must not be painted as a loss
        # merely because this application's candidate roster omits it.
        unrepresented = sum(vector) - sum(votes.values())
        if unrepresented > max(votes.values(), default=0):
            continue
        for cid, value in votes.items():
            rows.append({'race_id': race_id, 'candidate_id': cid, 'geoid': gid, 'votes': value,
                         'total_votes': sum(vector), 'pct_reporting': contest['progress'], 'is_final': False,
                         'source_name': source_name, 'source_url': source_url})
    return rows, {'status': 'validated', 'municipalities': len({r['geoid'] for r in rows}),
                  'unassigned': unknown, 'incomplete': sorted(incomplete), 'source_votes': sum(totals),
                  'mapped_votes': sum(sum(v) for gid, v in units.items() if gid not in incomplete)}


def fetch_county(job):
    county, source, event = job
    jurisdiction = source['jurisdiction']
    eid = event['id']
    folder = CACHE / county['county_fips'] / re.sub(r'[^a-zA-Z0-9_-]', '_', eid)
    folder.mkdir(parents=True, exist_ok=True)
    url = f'https://app.enhancedvoting.com/results/public/api/elections/{jurisdiction}/{eid}'
    info = {'county_fips': county['county_fips'], 'county': county['county'], 'state': county['state'],
            'source_url': f'https://app.enhancedvoting.com/results/public/{jurisdiction}/elections/{eid}',
            'jurisdiction': jurisdiction, 'event': eid, 'election_date': event['date'], 'contests': []}
    try:
        with httpx.Client(timeout=25, follow_redirects=True, headers={'User-Agent': 'Mozilla/5.0'}) as client:
            response = client.get(url + '/data')
            response.raise_for_status()
            data = response.json()
            (folder / 'data.json').write_bytes(response.content)
            info['sha256'] = hashlib.sha256(response.content).hexdigest()
            election = data['election']
            if election['electionDate'] != event['date'] or not election.get('isProduction'):
                raise ValueError('Source election identity/date is not the discovered production event')
            if election.get('precinctResultsProtected') or not election.get('includePrecinctResults'):
                info.update(status='detail_unavailable', reason='Source does not publish public precinct detail')
                return info
            info['stage'] = 'PRIMARY' if election['isPrimary'] else 'GENERAL'
            for item in data['ballotItems']:
                title = english(item['name'])
                if not contest_scope(title):
                    continue
                detail_path = folder / (item['id'] + '.json')
                if detail_path.exists():
                    payload = json.loads(detail_path.read_bytes())
                    # Details from a previous published version cannot be
                    # paired with the current summary.
                    if not election.get('publishVersionId') or payload.get('_terminal_version') != election.get('publishVersionId'):
                        payload = None
                else:
                    payload = None
                if payload is None:
                    response = client.get(url + '/data/ballot-item/' + item['id'])
                    response.raise_for_status()
                    payload = response.json()
                    payload['_terminal_version'] = election.get('publishVersionId')
                    detail_path.write_text(json.dumps(payload), encoding='utf8')
                try:
                    contest = enhanced_contest(payload)
                    detail = payload['ballotItemWithBreakdown']
                    for choice, original in zip(contest['choices'], detail['summaryResults']['ballotOptions'], strict=True):
                        choice['write_in'] = original.get('isWriteIn', False)
                    info['contests'].append(contest)
                except (ValueError, KeyError, TypeError) as exc:
                    info.setdefault('rejected', []).append({'title': title, 'reason': str(exc)[:200]})
            info['status'] = 'fetched'
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        info.update(status='failed', error=f'{type(exc).__name__}: {exc}'[:300])
    return info


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--state', action='append')
    parser.add_argument('--county', help='One exact five-digit county FIPS')
    args = parser.parse_args(argv)
    inventory = json.loads((DISCOVERY / 'county_inventory.json').read_bytes())
    jobs = [(c, s, e) for c in inventory if (not args.state or c['state'] in args.state)
            and (not args.county or c['county_fips'] == args.county)
            for s in c['sources'] if s['platform'] == 'enhanced'
            for e in s['events'] if 'special' not in e['name'].lower()
            and (e['date'] == '2026-11-03' or any(k in e['name'].lower() for k in ['primary', 'general']))]
    AUDIT.mkdir(parents=True, exist_ok=True)
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for info in pool.map(fetch_county, jobs):
            results.append(info)
            print('fetched', info['state'], info['county'], info['election_date'], info['status'], len(info['contests']), flush=True)
    # All network requests finish before opening database transactions.
    from app.db import SessionLocal
    reports = []
    for info in results:
        report = {k: v for k, v in info.items() if k != 'contests'}
        report['contests'] = []
        reports.append(report)
        if info['status'] != 'fetched':
            continue
        with SessionLocal() as db:
            matcher = expansion.RaceMatcher(db, info['county_fips'][:2], date.fromisoformat(info['election_date']))
            geography = CountyMunicipalities(info['county_fips'][:2])
            rows = []
            claimed = set()
            for contest in info['contests']:
                scope = contest_scope(contest['title'])
                race, columns = candidate_columns(matcher, scope, info['stage'], contest['choices'])
                if not race:
                    report.setdefault('unmatched_races', []).append(contest['title'])
                    continue
                if race.id in claimed:
                    raise ValueError(f'Two source contests match one race {race.id}')
                claimed.add(race.id)
                name = f'{info["state"]} {info["county"]} {info["election_date"]} verified municipal returns'
                added, detail = municipal_rows(race.id, columns, contest, geography, info['county_fips'], name, info['source_url'])
                rows.extend(added)
                report['contests'].append({'race_id': race.id, 'title': contest['title'], **detail})
            expansion.load_verified(db, rows, report, args.apply)
        print('validated', info['county'], info['stage'], report['loader']['loaded'], 'rows', flush=True)
    output = {'checked_at': datetime.now(timezone.utc).isoformat(), 'applied': args.apply, 'sources': reports}
    label = args.county or '-'.join(args.state or ['all'])
    path = AUDIT / f'enhanced_{label}_{"applied" if args.apply else "dry_run"}.json'
    path.write_text(json.dumps(output, indent=2), encoding='utf8')
    print('Report', path)


if __name__ == '__main__':
    main()
