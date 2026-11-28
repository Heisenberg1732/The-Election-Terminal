"""D.C. BOE's public 2026 returns for Initiative 86 and for the Delegate to the U.S. House, including the eight wards.

The national feed has an empty Initiative 86 shell and carries no delegate race at all. Read the BOE's actual
published returns instead. Precinct completion and certification are distinct;
the BOE's explicit winner flag is an official projection, not certification.

The delegate contest is a ranked-choice contest on the BOE's site (IsRCV). The returns it lists are first choices; a winner
flagged there with a first-choice majority needs no later round, and a contest with no such majority is refused here (nothing is
guessed about transfers) rather than shown as a plurality result.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import time

import httpx

from app.models.election import ElectionType, OfficeType
from app.services.results_provider import RaceResultRecord, ResultsProvider, REPORTING_BASIS_PRECINCTS

BASE = 'https://electionresults.dcboe.org'
SLUG = '2026-General-Election'


def parse(info, citywide, wards, race, when=None):
    if (info.get('ElectionDate', '')[:10] != '2026-11-03' or info.get('ElectionCode') != 'G'
            or info.get('ElectionName') != 'General Election'):
        raise ValueError('wrong DC election')
    when = when or datetime.now(timezone.utc)
    published = datetime.fromisoformat(info['LastUpdated'].replace('Z', '+00:00'))
    if published.tzinfo is None or published > when:
        raise ValueError('invalid DC publication time')
    counted, total = info['PrecinctsCounted'], info['TotalPrecincts']
    if not isinstance(total, int) or total <= 0 or not isinstance(counted, int) or not 0 <= counted <= total:
        raise ValueError('invalid DC precinct progress')
    final = info.get('ElectionResultsTypeName') == 'Certified Results'
    choices = {c.party.upper(): c for c in race.candidates}
    if set(choices) != {'YES', 'NO'}:
        raise ValueError('unexpected DC database roster')

    def convert(data, unit):
        found = [r for r in data if r.get('ContestNumber') == 364 and r.get('OfficeName') == 'INITIATIVE MEASURE NO. 86']
        if len(found) != 1 or found[0].get('IsRCV') is not False:
            raise ValueError('DC initiative identity changed')
        row = found[0]
        expected = {1: ('Yes, to approve', 'YES'), 2: ('No, to reject', 'NO')}
        items = [c for c in row['ElectionData'] if c.get('CandidateNumber') in expected]
        if len(items) != 2 or {c['CandidateNumber'] for c in items} != set(expected):
            raise ValueError('incomplete DC choices')
        for c in row['ElectionData']:
            if c.get('CandidateNumber') not in expected and c.get('Contestant') not in ('OVER VOTES', 'UNDER VOTES'):
                raise ValueError('unreviewed DC choice')
        for c in items:
            if c['Contestant'] != expected[c['CandidateNumber']][0] or c['PartyCode'] != 'NPN':
                raise ValueError('DC choice identity changed')
            if isinstance(c['Votes'], bool) or not isinstance(c['Votes'], int) or c['Votes'] < 0:
                raise ValueError('invalid DC count')
        votes = sum(c['Votes'] for c in items)
        if any(c['TotalVotes'] != votes for c in items):
            raise ValueError('DC counts do not reconcile')
        winners = [c for c in items if c.get('IsWinner') is True]
        result = []
        for c in items:
            candidate = choices[expected[c['CandidateNumber']][1]]
            result.append(RaceResultRecord(candidate.name, unit, c['Votes'], c['Votes']/votes if votes else 0,
                counted/total if unit is None else 0, final, when, REPORTING_BASIS_PRECINCTS if unit is None else 'unknown',
                published, candidate.id, 'dcboe:2026-General-Election:364',
                network_call=unit is None and len(winners) == 1 and c.get('IsWinner') is True))
        return result

    records = convert(citywide, None)
    for ward, data in wards.items():
        if str(ward) not in {str(i) for i in range(1, 9)}:
            raise ValueError('unknown DC ward')
        if any(r.get('ContestNumber') == 364 and r.get('WardNumber') != int(ward) for r in data):
            raise ValueError('DC ward identity changed')
        records.extend(convert(data, f'110{int(ward):02d}'))
    return records if any(r.votes for r in records if r.county_fips is None) else None


DELEGATE_CONTEST = 4
DELEGATE_OFFICE = 'DELEGATE TO THE HOUSE OF REPRESENTATIVES FROM THE DISTRICT OF COLUMBIA'
SOURCE_DELEGATE = 'dcboe:2026-General-Election:4'


def _person(contestant):
    """The BOE writes a candidate as "DEM Robert White": party code, then name. A write-in line has no code."""
    parts = str(contestant).strip().split(' ', 1)
    return parts[1].strip() if len(parts) == 2 and parts[0].isupper() and 2 <= len(parts[0]) <= 4 else str(contestant).strip()


def _key(value):
    return ''.join(ch for ch in str(value).casefold() if ch.isalnum())


def parse_delegate(info, citywide, wards, race, when=None):
    """The delegate contest's rows for `race`, citywide and by ward. Every name must match a candidate already on the race's roster
    and the counts must reconcile with the BOE's own total; anything else raises, because a wrong attribution is worse than no data."""
    if (info.get('ElectionDate', '')[:10] != '2026-11-03' or info.get('ElectionCode') != 'G'
            or info.get('ElectionName') != 'General Election'):
        raise ValueError('wrong DC election')
    when = when or datetime.now(timezone.utc)
    published = datetime.fromisoformat(info['LastUpdated'].replace('Z', '+00:00'))
    if published.tzinfo is None or published > when:
        raise ValueError('invalid DC publication time')
    counted, total = info['PrecinctsCounted'], info['TotalPrecincts']
    if not isinstance(total, int) or total <= 0 or not isinstance(counted, int) or not 0 <= counted <= total:
        raise ValueError('invalid DC precinct progress')
    final = info.get('ElectionResultsTypeName') == 'Certified Results'
    roster = {_key(c.name): c for c in race.candidates if not c.withdrawn}

    def convert(data, unit):
        found = [r for r in data if r.get('ContestNumber') == DELEGATE_CONTEST and r.get('OfficeName') == DELEGATE_OFFICE]
        if len(found) != 1:
            raise ValueError('DC delegate contest identity changed')
        items = [c for c in found[0]['ElectionData'] if c.get('Contestant') not in ('OVER VOTES', 'UNDER VOTES')]
        if not items:
            raise ValueError('no DC delegate choices')
        for c in items:
            if isinstance(c['Votes'], bool) or not isinstance(c['Votes'], int) or c['Votes'] < 0:
                raise ValueError('invalid DC count')
        votes = sum(c['Votes'] for c in items)
        if any(c['TotalVotes'] != votes for c in items):
            raise ValueError('DC counts do not reconcile')
        flagged = [c for c in items if c.get('IsWinner') is True]
        if unit is None and flagged and 2 * flagged[0]['Votes'] <= votes:
            raise ValueError('DC delegate winner has no first-choice majority; ranked-choice rounds are not read here')
        out = []
        for c in items:
            candidate = roster.get(_key(_person(c['Contestant'])))
            if candidate is None:
                raise ValueError(f"unmatched DC delegate candidate {c['Contestant']!r}")
            out.append(RaceResultRecord(candidate.name, unit, c['Votes'], c['Votes']/votes if votes else 0,
                counted/total if unit is None else 0, final, when, REPORTING_BASIS_PRECINCTS if unit is None else 'unknown',
                published, candidate.id, SOURCE_DELEGATE,
                network_call=unit is None and len(flagged) == 1 and c.get('IsWinner') is True))
        return out

    records = convert(citywide, None)
    for ward, data in wards.items():
        if str(ward) not in {str(i) for i in range(1, 9)}:
            raise ValueError('unknown DC ward')
        if any(r.get('ContestNumber') == DELEGATE_CONTEST and r.get('WardNumber') != int(ward) for r in data):
            raise ValueError('DC ward identity changed')
        records.extend(convert(data, f'110{int(ward):02d}'))
    return records if any(r.votes for r in records if r.county_fips is None) else None


class DCBallotResultsProvider(ResultsProvider):
    GENERAL_ELECTION_READY = True
    STATE_FIPS_COVERAGE = frozenset({'11'})

    def __init__(self):
        self._http_client = None
        self._owns_http_client = False
        self._cache = None
        self._lock = asyncio.Lock()

    def covers_race(self, race):
        return (race.office.state_fips == '11' and race.election_type == ElectionType.GENERAL and str(race.election_date) == '2026-11-03'
            and ((race.office.type == OfficeType.BALLOT_MEASURE and race.id == 6006)
                 or (race.office.type == OfficeType.HOUSE and race.office.district == '98')))

    def _client(self):
        self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(15, connect=5))
        self._owns_http_client = True
        return self._http_client

    async def fetch_results(self, race):
        if not self.covers_race(race):
            return None
        async with self._lock:
            if self._cache is None or time.monotonic()-self._cache[0] > 60:
                http = await self._ready_client()
                sem = asyncio.Semaphore(3)
                async def get(path):
                    async with sem:
                        response = await http.get(BASE + path)
                        response.raise_for_status()
                        if len(response.content) > 10*1024*1024:
                            raise ValueError('oversized DC feed')
                        return response.json()
                info, citywide, *ward_rows = await asyncio.gather(
                    get('/electionResults/getElectionInfo/' + SLUG), get('/cityWide/getCityWide/' + SLUG),
                    *(get(f'/ward/getWard/{SLUG}/{i}') for i in range(1, 9)))
                wards = {str(i): value for i, value in enumerate(ward_rows, 1)}
                self._cache = time.monotonic(), (info, citywide, wards), {}
            started, raw, parsed = self._cache
            if race.id not in parsed:
                parse_race = parse_delegate if race.office.type == OfficeType.HOUSE else parse
                parsed[race.id] = parse_race(raw[0], raw[1], raw[2], race)
            return parsed[race.id]
