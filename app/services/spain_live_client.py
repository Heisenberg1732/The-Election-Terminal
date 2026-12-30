"""Public RTVE returns, attributed by RTVE to Spain's Interior Ministry.

Observed 27 November 2026 in the public Congress/Senate pages and their
Backbone JSON requests. No credentials, paid feed, or AI service is involved.
The 2026 payloads currently contain zero counts; those are readiness probes,
not evidence of live election returns. Candidate votes in the Senate are
multiple selections per ballot and must never be presented as voter turnout.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
import json
import re

import requests

from app.services import call_characterization as characterization
from app.services import spain_client, spain_projection, vote_shares
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'app/static/data'
OUT = DATA / 'spain_election_results.json'
HEALTH = ROOT / 'data/spain_results_health.json'
BASE = 'https://resultados-elecciones.rtve.es/datos'
HEADERS = {'User-Agent': 'TheElectionTerminal/1.0 (public election results)'}
MAX_BYTES = 4_000_000


def url(chamber, kind, slug=None):
    suffix = f'/{slug}/2026-{kind}-{slug}.json' if slug else f'/2026-{kind}.json'
    return f'{BASE}/{chamber}/2026/11/{kind}{suffix}'


def fetch_json(address):
    """Only the reviewed public, election-specific JSON namespace."""
    parsed = urlsplit(address)
    if (parsed.scheme != 'https' or parsed.hostname != 'resultados-elecciones.rtve.es'
            or parsed.port not in (None, 443) or parsed.username or parsed.password
            or not re.fullmatch(r'/datos/(congreso|senado)/2026/11/[a-z0-9/-]+\.json', parsed.path)):
        raise ValueError('Unreviewed Spain results URL')
    with requests.get(address, headers=HEADERS, timeout=(4, 12), stream=True, allow_redirects=False) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError('Spain results source redirected or did not return data')
        chunks, size = [], 0
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError('Spain results response exceeds size limit')
            chunks.append(chunk)
    return json.loads(b''.join(chunks).decode('utf-8-sig'))


def number(value, *, percentage=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValueError('Invalid Spain results number')
    if percentage:
        if not 0 <= value <= 100:
            raise ValueError('Invalid Spain count percentage')
    elif int(value) != value:
        raise ValueError('Fractional vote or seat count')
    return value if percentage else int(value)


def validate_election(payload):
    if payload.get('anyo') != 2026:
        raise ValueError('Spain results refer to a different election year')
    if any(payload.get(k) for k in ('test', 'isTest', 'simulation', 'prueba', 'simulacro')):
        raise ValueError('Spain test results are not production returns')


def stamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Spain source timestamp has no timezone')
    return result


def parties(rows, *, candidate=False):
    result, seen = [], set()
    for row in rows:
        pid = str(row['cod_candidatura'])
        ident = (pid, row.get('orden'), row.get('nombre')) if candidate else pid
        if ident in seen:
            raise ValueError('Duplicate Spain candidate/list identity')
        seen.add(ident)
        entry = {'id': pid, 'abbrev': str(row.get('siglas_n') or row['siglas']),
                 'name': str(row.get('siglas_n') or row['siglas']),
                 'sourceName': str(row['siglas']), 'votes': number(row['votos']),
                 'votePct': number(row['porcentaje'], percentage=True),
                 'seats': number(row['escanos'])}
        if candidate:
            entry.update(name=str(row['nombre']), candidateId=f"{pid}:{row['orden']}:{row['nombre']}")
            if entry['seats'] > 1:
                raise ValueError('A Senate candidate cannot hold multiple seats')
        result.append(entry)
    return sorted(result, key=lambda p: (-p['votes'], p['id']))


def unit(row, *, candidate=False):
    progress = number(row['escrutado'], percentage=True)
    entries = parties(row['partidos'], candidate=candidate)
    seats = number(row['escanos_total'])
    if sum(p['seats'] for p in entries) > seats:
        raise ValueError('Reported Spain seats exceed the constituency magnitude')
    votes = sum(p['votes'] for p in entries)
    if votes and not candidate:        # shares of the votes for the lists: the source's own also count blank ballots, so they stop short of 100
        vote_shares.restate_rows(entries, pct_key='votePct')
    if progress == 0 and (votes or any(p['seats'] for p in entries)):
        raise ValueError('Votes or seats with zero counting progress')
    # Votes still to be counted: the source's own pending figure where it publishes one (the Congress province map), nothing left once the count is complete, otherwise unknown.
    pending = row.get('votos_pendientes')
    left = number(pending) if pending is not None else (0 if progress >= 100 else None)
    return {'candidates' if candidate else 'parties': entries,
            'votes': votes, 'reportedSeats': sum(p['seats'] for p in entries),
            'pctCounted': progress, 'reportingBasis': 'source_scrutiny',
            'certified': False, 'votesLeft': left}


def collect(fetcher=fetch_json):
    """Validate national and constituency identities before any publication."""
    addresses = [url(c, k) for c in ('congreso', 'senado') for k in ('resultados', 'mapa')]
    with ThreadPoolExecutor(max_workers=4) as pool:
        payloads = dict(zip(addresses, pool.map(fetcher, addresses)))
    national, maps = {}, {}
    for chamber, expected in [('congreso', 350), ('senado', 209)]:
        record = payloads[url(chamber, 'resultados')]['resultados']
        validate_election(record)
        if number(record['escanos_total']) != expected:
            raise ValueError('Spain chamber seat total differs from the verified election')
        stamp(record['lastModifiedTime'])
        national[chamber] = {**unit(record), 'sourceUpdatedAt': record['lastModifiedTime']}
        # The Senate map has no year field: its fixed URL, current-year
        # companion result, roster and seat allocations are checked together.
        map_data = payloads[url(chamber, 'mapa')]
        if 'anyo' in map_data:
            validate_election(map_data)
        zones = [z for z in map_data['mapa']['zonas'] if z['id_provincia'] != 99]
        if len({z['id_provincia'] for z in zones}) != len(zones):
            raise ValueError('Duplicate Spain constituency')
        maps[chamber] = zones
    congress = json.loads((DATA/'spain_provinces.geojson').read_text(encoding='utf-8'))['features']
    senate = json.loads((DATA/'spain_senate_constituencies.geojson').read_text(encoding='utf-8'))['features']
    by_code = {int(f['id'][4:6]): f['id'] for f in congress}
    if set(by_code) != {z['id_provincia'] for z in maps['congreso']}:
        raise ValueError('Spain Congress coverage differs from all 52 provinces')
    allocations = json.loads((DATA/'spain_congress_magnitudes_2026.json').read_text(encoding='utf-8'))['provinces']
    provinces = {}
    for z in maps['congreso']:
        ident = by_code[z['id_provincia']]
        if z['escanos_total'] != allocations[ident]['seats']:
            raise ValueError('Spain provincial seats differ from the convocation decree')
        provinces[ident] = {**unit(z), 'sourceName': z['nombre']}
        if z.get('id_autonomia') is not None:
            provinces[ident]['community'] = str(z['id_autonomia'])
    if all(row['votesLeft'] is not None for row in provinces.values()):
        national['congreso']['votesLeft'] = sum(row['votesLeft'] for row in provinces.values())
    # Exact source-published island codes; mainland codes are INE provinces.
    islands = {71:'SEN-ES532',72:'SEN-ES533',73:'SEN-ES531',74:'SEN-ES531-FORMENTERA',
               351:'SEN-ES705',352:'SEN-ES708',353:'SEN-ES704',384:'SEN-ES709',
               385:'SEN-ES707',386:'SEN-ES706',387:'SEN-ES703'}
    bindings = {}
    for z in maps['senado']:
        ident = islands.get(z['id_provincia']) or by_code.get(z['id_provincia'])
        if not ident or ident in bindings:
            raise ValueError('Unmapped or duplicate Senate constituency')
        bindings[ident] = z
    expected_senate = {f['id']: f['properties']['seats'] for f in senate}
    if set(bindings) != set(expected_senate) or len(bindings) != 60:
        raise ValueError('Spain Senate coverage differs from all 60 constituencies')
    for ident, z in bindings.items():
        if z['escanos_total'] != expected_senate[ident]:
            raise ValueError('Spain Senate seat allocation mismatch')
    return {'national':national,'provinces':provinces,'senateBindings':bindings,
            'sourceUrls':addresses}


def add_seat_chances(provinces):
    """Each province's chance, per list, of holding a first, second, ... seat in the final count (spain_projection.seat_chances), where enough of it is counted."""
    chances = spain_projection.seat_chances(provinces)
    for ident, row in provinces.items():
        if ident in chances:
            row['seatChances'] = chances[ident]
        else:
            row.pop('seatChances', None)


def add_win_chances(constituencies):
    """Each Senate candidate's chance of winning a seat (spain_projection.senate_chances), where enough of the constituency is counted."""
    chances = spain_projection.senate_chances(constituencies)
    for ident, row in constituencies.items():
        if ident in chances:
            row['winChances'] = chances[ident]
        else:
            row.pop('winChances', None)


def add_projections(data, previous):
    """Each chamber's projected seats (`seatProjection`), the call for the party finishing with the most seats (`projection`, made at 99.5% once the count is past "too early") and the
    "Too Early / Too Close to Call" label (`callCharacterization`), from the same rules as every other country."""
    for key, project, units in (('congress', spain_projection.project_congress, 'provinces'), ('senate', spain_projection.project_senate, 'constituencies')):
        chamber = data[key]
        rows = chamber[units]
        earlier = previous.get(key, {})
        if 'seatProjection' in chamber and earlier.get(units) == rows and earlier.get('pctCounted') == chamber.get('pctCounted'):
            continue                                              # nothing new has been counted: the standing projection stands (and costs nothing to keep)
        if key == 'congress':
            block = project(rows, community_of={ident: str(row.get('community') or 'ES') for ident, row in rows.items()})
        else:
            block = project(rows)
        if block is None:
            for field in ('seatProjection', 'projection', 'callCharacterization'):
                chamber.pop(field, None)
            continue
        counted = sum((party.get('votes') or 0) for row in rows.values() for party in row.get('parties' if key == 'congress' else 'candidates') or [])
        fraction = chamber['pctCounted'] / 100 if chamber.get('pctCounted') is not None else None
        common = dict(live=counted > 0, is_final=block['final'], counted_votes=counted, fraction_counted=fraction, batches=None, contenders=len(block['lists']))
        early = characterization.characterize(called=False, **common)
        call = spain_projection.largest_party_call(block, too_early=bool(early and early.state == characterization.TOO_EARLY), previous=previous.get(key, {}).get('projection'))
        unreported = block.get('unreportedSeats') or 0
        if call and call['state'] == 'PROJECTED' and unreported:                # seats with nothing reported could still not close the gap
            ranked = sorted(block['lists'].values(), key=lambda entry: -entry['seats'])
            if len(ranked) > 1 and ranked[0]['low'] <= ranked[1]['high'] + unreported:
                call = {**call, 'state': 'UNCALLED', 'candidate': None}
        chamber['seatProjection'] = block
        chamber['projection'] = call
        chamber['callCharacterization'] = characterization.as_json(characterization.characterize(called=bool(call and call['state'] == 'PROJECTED'), **common))


def refresh(now=None, *, fetcher=fetch_json):
    now = now or datetime.now(timezone.utc)
    snapshot = collect(fetcher)
    # Before all polls close even an accessible page can contain rehearsal
    # figures. Only source/coverage health is updated, never election votes.
    health = {'checkedAt':now.isoformat(),'provider':'RTVE / Ministerio del Interior',
              'congressProvinces':52,'senateConstituencies':60,'senateElectedSeats':209,
              'sourceUrls':snapshot['sourceUrls'],'status':'waiting_for_poll_close'}
    if not spain_client.all_polls_closed(now):
        atomic_write_json(HEALTH, health)
        return False
    previous = json.loads(OUT.read_text(encoding='utf-8'))
    data = json.loads(json.dumps(previous))
    for chamber, key in [('congreso','congress'),('senado','senate')]:
        block = snapshot['national'][chamber]
        if block['votes'] or block['reportedSeats']:
            modified = stamp(block['sourceUpdatedAt'])
            if modified < max(c.close_et for c in spain_client.poll_closes_et()):
                raise ValueError('Spain positive counts retain a pre-election/test timestamp')
            old = data[key].get('sourceUpdatedAt')
            if old and modified < stamp(old):
                raise ValueError('Spain source regressed to an older published batch')
            data[key].update(block)
    for ident, row in snapshot['provinces'].items():
        if row['votes'] and snapshot['national']['congreso']['votes']:
            data['congress']['provinces'][ident].update(row)
    # Senate choices are people, not party lists. Fetch only published
    # constituency paths, in four bounded workers, after real counting starts.
    def read_senate(item):
        ident, z = item
        if not z['escrutado']:
            return ident, None
        address = url('senado','resultados',z['nNormalizado'])
        raw = fetcher(address)['resultados']
        validate_election(raw)
        if raw['escanos_total'] != z['escanos_total']:
            raise ValueError('Senate candidate response belongs to a different constituency')
        if stamp(raw['lastModifiedTime']) < max(c.close_et for c in spain_client.poll_closes_et()):
            raise ValueError('Senate candidate return has a rehearsal timestamp')
        return ident, {**unit(raw,candidate=True),'sourceUrl':address,'sourceUpdatedAt':raw['lastModifiedTime']}
    def safe_senate(item):
        try:
            ident, row = read_senate(item)
            return ident, row, None
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            return item[0], None, str(exc)[:300]
    failures = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for ident, row, error in pool.map(safe_senate, snapshot['senateBindings'].items()):
            if error:
                failures[ident] = error
            if row and row['votes']:
                old = data['senate']['constituencies'][ident].get('sourceUpdatedAt')
                if old and stamp(row['sourceUpdatedAt']) < stamp(old):
                    # The publisher's caches can hand back an earlier copy of one constituency: keep the newer return already stored, without holding back everything else.
                    failures[ident] = 'Senate constituency batch is older than the stored return'
                    continue
                data['senate']['constituencies'][ident].update(row)
    health['failedSenateConstituencies'] = failures
    try:
        add_seat_chances(data['congress']['provinces'])
        add_win_chances(data['senate']['constituencies'])
        add_projections(data, previous)
    except Exception as exc:                      # a modelling fault must never hold back the official count
        health['seatChanceError'] = str(exc)[:300]
    changed = data != previous
    health['status'] = 'counting' if any(data[k].get('votes') or data[k].get('reportedSeats') for k in ('congress','senate')) else 'waiting_for_results'
    if changed:
        data['meta'].update(status='COUNTING',sourceProvider=health['provider'],
                            sourceUrls=list(dict.fromkeys(data['meta']['sourceUrls']+snapshot['sourceUrls'])),
                            lastRetrieved=now.isoformat())
        atomic_write_json(OUT, data)
    atomic_write_json(HEALTH, health)
    return changed
