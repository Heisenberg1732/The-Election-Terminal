"""Public ABC election-night calls, kept separate from official VEC declarations.

Only explicit SAFE calls are imported. ABC modelled preference votes, vote
estimates and photos are deliberately not imported into official vote counts.
"""
from __future__ import annotations

import json
from datetime import datetime

import requests
from bs4 import BeautifulSoup

from app.services.vec_client import slug

URL = 'https://www.abc.net.au/news/elections/vic/2026/results'
PARTIES = frozenset({'ALP', 'LIB', 'NAT', 'GRN', 'ONP', 'IND', 'VS'})


def parse(page: str, expected: set[str], poll_close: datetime) -> dict:
    node = BeautifulSoup(page, 'html.parser').find('script', id='__NEXT_DATA__')
    if node is None: raise ValueError('ABC current results data missing')
    payload = json.loads(node.string or node.get_text())

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get('results'), dict) and 'electorates' in x['results'] and 'meta' in x:
                yield x
                return  # its refetch parameters repeat this same component
            for v in x.values(): yield from walk(v)
        elif isinstance(x, list):
            for v in x: yield from walk(v)

    # ABC renders separate desktop/mobile widgets with identical returns.
    blocks = list({json.dumps({'meta': {k: b['meta'].get(k) for k in
        ('year','electionCode','chamberCode','totalSeats','zeroResults')},
        'results': b['results']}, sort_keys=True): b for b in walk(payload)}.values())
    if len(blocks) != 1: raise ValueError('Ambiguous ABC electorate results')
    block = blocks[0]
    meta = block['meta']
    if (str(meta.get('year')) != '2026' or meta.get('electionCode') != 'VIC26'
            or meta.get('chamberCode') != 'Assembly' or meta.get('totalSeats') != 88
            or meta.get('zeroResults') is not False):
        raise ValueError('ABC wrong election or initialization data')
    rows = block['results']['electorates']
    if len(rows) != 88 or {slug(r['name']) for r in rows} != expected:
        raise ValueError('ABC electorate roster mismatch')
    calls = {}
    for r in rows:
        if r.get('isSafe') is not True or r.get('isDoubtful') is not False: continue
        if not (r.get('predicted') or {}).get('predictionString', '').startswith('SAFE '): continue
        stamp = datetime.fromisoformat(r['updated'])
        if stamp.tzinfo is None or stamp < poll_close: raise ValueError('ABC stale/rehearsal call')
        party = r['leadingCandidate']['party']['code']
        if party not in PARTIES: continue
        names = {c['name'].strip() for c in r.get('swingDial', [])
                 if c.get('party', {}).get('code') == party and c.get('name', '').strip() not in {'', '-'}}
        candidate_name = next(iter(names)) if len(names) == 1 else None
        calls[slug(r['name'])] = {'partyId': party, 'candidateName': candidate_name, 'source': 'ABC News',
            'sourceUrl': URL, 'sourceUpdated': stamp.isoformat(), 'status': 'PROJECTED'}
    return calls


def fetch_calls(expected: set[str], poll_close: datetime) -> dict:
    response = requests.get(URL, timeout=(4, 12))
    response.raise_for_status()
    if response.url.rstrip('/') != URL: raise ValueError('ABC results redirected')
    if len(response.content) > 6_000_000: raise ValueError('ABC results oversized')
    return parse(response.text, expected, poll_close)
