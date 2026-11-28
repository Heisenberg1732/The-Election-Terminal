"""Pinned public NBC/NPR general feeds and explicitly reviewed joint tickets.

Only federal/statewide/measure contests are registered. Date, state, stage,
source choices and native local units are checked. Editorial calls and estimated
vote percentages never become certification. No county votes are allocated.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
import re
from pathlib import Path
import time

import httpx
from sqlalchemy.orm import joinedload

from app.models.election import ElectionType, Race, OfficeType
from app.services.results_provider import ResultsProvider, RaceResultRecord, REPORTING_BASIS_SOURCE_PROGRESS
from app.services.us_general_results import name_key

CONFIG=Path(__file__).resolve().parents[2]/'ingestion/us_statewide_secondary.json'
DATE='2026-11-03'
LOG=logging.getLogger(__name__)


@lru_cache(maxsize=2)
def _read(path,stamp):
    data=json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('election_date')!=DATE:raise ValueError('wrong secondary election date')
    return data


REGISTRY_RECHECK_SECONDS=2.0
_registry_seen={'path':None,'at':0.0,'value':None}


def registry():
    """The bindings file, re-checked on disk at most every REGISTRY_RECHECK_SECONDS: every race asks for it on every poll cycle, on the event loop, and two file-system calls apiece were a measured hotspot."""
    now = time.monotonic()
    path = str(CONFIG)
    seen = _registry_seen
    if seen['value'] is not None and seen['path'] == path and now - seen['at'] < REGISTRY_RECHECK_SECONDS:
        return seen['value']
    value = _read(path, CONFIG.stat().st_mtime_ns) if CONFIG.exists() else {'races': {}, 'aliases': {}, 'joint_tickets': {}}
    from app.services.ballot_measure_calls import registry as ballot_registry
    review = ballot_registry()
    value = {**value, 'aliases': {**value.get('aliases', {}), **review.get('aliases', {})},
             'races': {**value['races'], **review.get('secondary_bindings', {})}}
    seen.update(path=path, at=now, value=value)
    return value


def nbc_contests(data):
    """Only current result sections; never historical results or curated teasers."""
    out=[]
    for race in data.get('races',[]):
        summary=race.get('summary')
        if summary:
            # A district page's county detail is its `areas` (name, percentIn, candidates), not its mapData (which holds only the district itself). They are
            # added by NAME beside the mapData entries, so a binding reads them only when its units name them; every existing binding (FIPS keys) is untouched.
            local=dict(race.get('mapData') or {})
            for area in race.get('areas') or []:
                if isinstance(area,dict) and area.get('name') and 'candidates' in area and area['name'] not in local:
                    local[area['name']]=area
            out.append((summary,local,race.get('electionDate')))
        elif 'candidates' in race and 'district' in race:
            out.append((race,{},data.get('electionDate')))
    map_data=data.get('stateMapData') if isinstance(data.get('stateMapData'),list) else []
    for index,race in enumerate(data.get('ballotMeasures',[])):
        # A measure page's county detail is stateMapData[i] (county key -> candidate votes), index-aligned with ballotMeasures[i]; a binding reads it only through its own `units`.
        local=map_data[index] if index<len(map_data) and isinstance(map_data[index],dict) else {}
        out.append((race,local,DATE if str(race.get('raceId','')).startswith(DATE+'~') else None))
    # Some House pages group districts in tables.
    for table in data.get('districtTables') or []:
        for race in table.get('races') or []:
            out.append((race,{},data.get('electionDate')))
    return out


def source_key(row):
    return str(row.get('raceId') or 'H:'+str(row.get('district')))


def decode_fox(text):
    """Read published Nuxt JSON references; never evaluate page JavaScript."""
    match=re.search(r'<script\b[^>]*\bid=["\x27]__NUXT_DATA__["\x27][^>]*>(.*?)</script>',text,re.S)
    if not match:raise ValueError('Fox result payload missing')
    from app.services.feed_decoder import decode_json_bytes
    values=decode_json_bytes(match[1].encode('utf-8'));memo={}
    if not isinstance(values,list) or len(values)>200000:raise ValueError('invalid Fox reference table')
    def decode(index,depth=0):
        if not isinstance(index,int):return index
        if index<0:return None
        if depth>100 or index>=len(values):raise ValueError('invalid Fox reference')
        if index in memo:return memo[index]
        value=values[index]
        if isinstance(value,dict):
            out={};memo[index]=out
            out.update({key:decode(child,depth+1) for key,child in value.items()});return out
        if isinstance(value,list):
            if value and value[0] in ('ShallowReactive','Reactive','Ref','ShallowRef','EmptyRef'):return decode(value[1],depth+1)
            if value and value[0]=='Date':return value[1]
            out=[];memo[index]=out;out.extend(decode(child,depth+1) for child in value);return out
        return value
    root=decode(0)
    if not any(key.startswith('midterm-2026-ballotMeasureState-') for key in root.get('data',{})):
        raise ValueError('wrong Fox election namespace')
    return dict(namespace='2026-midterm',path=root.get('path'),ballotMeasures=root['pinia']['elections']['ballotMeasures'] or [])


def choices(row,vendor):
    if vendor=='nbc':
        return [(str(c['code']),c['name'],c.get('party'),c.get('votes')) for c in row['candidates']]
    if vendor=='fox':
        return [(str(c['candidate']['npid']),(c['candidate'].get('firstName','')+' '+c['candidate']['lastName']).strip(),
                 c['partyCode'],c['votes']['count']) for c in row['results']]
    return [(str(c['id']),((c.get('first','')+' '+c.get('last','')).strip()),c.get('party'),c.get('votes')) for c in row['candidates']]


def parse(data,binding,fetched_at=None):
    vendor=binding['vendor'];when=fetched_at or datetime.now(timezone.utc)
    if vendor=='nbc':
        if (str(data.get('electionSeason'))!='2026' or data.get('electionType')!='general'
                or data.get('stateAbbr')!=binding['state'] or data.get('enableLivePreview') is True):
            raise ValueError('wrong NBC environment/date/state/stage')
        found=[(r,local,day) for r,local,day in nbc_contests(data) if source_key(r)==binding['source_id']]
        if len(found)!=1:raise ValueError('NBC contest missing or ambiguous')
        row,local,day=found[0]
        if str(day)[:10]!=DATE or row.get('electionTypeCode','G')!=binding.get('nbc_type_code','G'):raise ValueError('wrong NBC contest date/stage')   # a special election's page carries its own type code (Ohio's Senate special: 'P')
        if binding.get('source_name')!=(row.get('officeName') or row.get('name') or row.get('raceName')):
            raise ValueError('NBC contest title changed')
        progress=row.get('percentIn')
        published=datetime.fromisoformat(data['currentTime'].replace('Z','+00:00')) if data.get('currentTime') else None
    elif vendor=='fox':
        if data.get('namespace')!='2026-midterm' or data.get('path')!=binding['page_path']:
            raise ValueError('wrong Fox election namespace')
        found=[r for r in data.get('ballotMeasures',[]) if r.get('raceName')==binding['source_id']]
        if len(found)!=1:raise ValueError('Fox measure missing or ambiguous')
        row=found[0];local={};progress=row.get('expectedPercentage');published=None
        if row.get('stateCode')!=binding['state'] or str(row.get('stateFips')).zfill(2)!=binding['fips']:
            raise ValueError('wrong Fox state')
    else:
        found=[r for r in data.get('results',[]) if str(r.get('id'))==binding['source_id']]
        if len(found)!=1:raise ValueError('NPR contest missing or ambiguous')
        row=found[0];local={};progress=row.get('eevp')
        if (row.get('test') is not False or row.get('state')!=binding['state'] or row.get('type') not in ('General','Special General')
                or row.get('office')!=binding.get('source_office','I') or row.get('level')!='state'
                or (row.get('description') or row.get('officeName'))!=binding['source_name']):raise ValueError('wrong NPR identity/stage/environment')
        published=datetime.fromtimestamp(row['updated']/1000,timezone.utc)
        if published.year!=2026 or published<datetime(2026,10,1,tzinfo=timezone.utc):raise ValueError('stale NPR election namespace')
    if published and published.timestamp()>when.timestamp()+600:raise ValueError('future source timestamp')
    pct=float(progress or 0)/(1 if vendor=='npr' else 100)     # NPR's eevp is already a fraction (0.0618 = 6.18% in; 545 of 8,834 precincts), the other feeds' progress is a percent
    if not 0<=pct<=1:raise ValueError('invalid source progress')
    expected=binding['choices']
    if len({c['candidate_id'] for c in expected.values()})!=len(expected):raise ValueError('colliding secondary identities')
    def reviewed_choices(row):
        items = choices(row, vendor)
        ignored = binding.get('ignored_nonvote_choices', {})
        for code, name, party, _votes in items:
            if code in ignored and (name != ignored[code]['name'] or party != ignored[code]['party']):
                raise ValueError('secondary nonvote identity changed')
        return [c for c in items if c[0] not in ignored]
    source=reviewed_choices(row)
    if len(source)!=len({c[0] for c in source}) or {c[0] for c in source}!=set(expected):raise ValueError('secondary roster changed')
    def convert(items,unit,progress):
        if {c[0] for c in items}!=set(expected) or len(items)!=len(expected):raise ValueError('incomplete local roster')
        total=0
        for code,name,party,votes in items:
            choice=expected[code]
            if name!=choice['source_name'] or party!=choice['source_party']:raise ValueError('secondary choice changed')
            if isinstance(votes,bool) or not isinstance(votes,int) or votes<0:raise ValueError('invalid secondary vote count')
            total+=votes
        return [RaceResultRecord(expected[code]['db_name'],unit,votes,votes/total if total else 0,
            progress,False,when,REPORTING_BASIS_SOURCE_PROGRESS,published,expected[code]['candidate_id'],
            f'{vendor}_general:{binding["source_id"]}') for code,_,_,votes in items]
    national=convert(source,None,pct)
    if vendor=='nbc':
        won={str(c['code']) for c in row['candidates'] if c.get('isWinner') is True}
        if len(won)==1:                                   # exactly one projected winner; a multi-winner or empty flag set is never treated as a call
            winner_id=expected[next(iter(won))]['candidate_id']
            national=[replace(r,network_call=True) if r.candidate_id==winner_id else r for r in national]
    elif vendor == 'fox':
        won = {str(c['candidate']['npid']) for c in row['results'] if c.get('isWinner') is True}
        if len(won) == 1:
            winner_id = expected[next(iter(won))]['candidate_id']
            national = [replace(r, network_call=r.candidate_id == winner_id) for r in national]
    elif vendor == 'npr' and row.get('called') is True and row.get('raceCallStatus') == 'Called':
        won = {str(c['id']) for c in row['candidates'] if c.get('winner') == 'X'}
        if len(won) == 1:
            winner_id = expected[next(iter(won))]['candidate_id']
            national = [replace(r, network_call=r.candidate_id == winner_id) for r in national]
    if not any(r.votes for r in national):return None
    if vendor=='nbc' and row.get('votes') is not None and sum(r.votes for r in national)!=row['votes']:
        raise ValueError('secondary candidate totals do not reconcile')
    for key,unit in binding.get('units',{}).items():
        detail=local.get(key)
        if not detail:continue
        try:
            localpct=float(detail.get('percentIn') or 0)/100
            if not 0<=localpct<=1:continue
            national.extend(convert(reviewed_choices(detail),unit,localpct))
        except (ValueError,KeyError,TypeError):
            LOG.warning('secondary local unit withheld: %s %s',binding['source_id'],key)
    return national


def permits_batch(race,rows):
    if not rows:return False
    statewide=[r for r in rows if r.county_fips is None]
    if not statewide:return False
    provider=statewide[0].source_provider
    target={r.candidate_id for r in statewide}
    for b in registry()['races'].get(str(race.id),[]):
        if provider==f'{b["vendor"]}_general:{b["source_id"]}' and all(r.source_provider==provider for r in statewide):
            return target=={c['candidate_id'] for c in b['choices'].values()}
    ticket=registry().get('joint_tickets',{}).get(str(race.id))
    return bool(ticket and provider==f'joint_ticket:{ticket["source_race_id"]}'
                and target=={c['candidate_id'] for c in ticket['choices'].values()}
                and all(r.source_provider==provider for r in rows))


class StatewideSecondaryResultsProvider(ResultsProvider):
    GENERAL_ELECTION_READY=True
    CACHE_TTL_SECONDS=15.0

    def __init__(self):
        self._http_client=None;self._owns_http_client=False
        self._cache={};self._locks={};self._failures={};self._sem=asyncio.Semaphore(4)

    def covers_state(self,fips):
        data = registry()
        if getattr(self, '_coverage_registry', None) is not data:
            self._coverage_states = frozenset(b['fips'] for group in data['races'].values() for b in group)
            self._coverage_registry = data
        return fips in self._coverage_states

    async def _expire_cache(self):
        now = time.monotonic()
        if now - getattr(self, '_pruned_at', -1e9) < 5:
            return
        self._pruned_at = now
        # Expired entries already trigger a new download on their next use;
        # keeping them forever only retains otherwise unused decoded feeds.
        retired = [self._cache.pop(key) for key, value in tuple(self._cache.items()) if now - value[0] > self.CACHE_TTL_SECONDS]
        if retired:
            await asyncio.to_thread(retired.clear)

    def covers_race(self,race):
        return race.election_type==ElectionType.GENERAL and str(race.election_date)==DATE and str(race.id) in registry()['races']

    async def fetch_results(self,race):
        if not self.covers_race(race):return None
        await self._expire_cache()
        selected = None
        projected = set()
        for binding in registry()['races'][str(race.id)]:
            if binding['fips']!=race.office.state_fips or binding['office_type']!=race.office.type.value:continue
            url=binding['url']
            try:
                async with self._locks.setdefault(url,asyncio.Lock()):
                    if self._failures.get(url,0)>time.monotonic():continue
                    cached=self._cache.get(url)
                    if cached is None or time.monotonic()-cached[0]>self.CACHE_TTL_SECONDS:
                        if self._http_client is None:
                            if not hasattr(self, '_client_init_lock'):
                                self._client_init_lock = asyncio.Lock()
                            async with self._client_init_lock:
                                if self._http_client is None:
                                    self._http_client=await asyncio.to_thread(httpx.AsyncClient,timeout=httpx.Timeout(15,connect=5),follow_redirects=False)
                                    self._owns_http_client=True
                        async with self._sem:
                            response=await self._http_client.get(url)
                        if response.status_code==429:
                            retry=response.headers.get('retry-after','30')
                            self._failures[url]=time.monotonic()+(min(int(retry),900) if retry.isdigit() else 30)
                        response.raise_for_status()
                        if len(response.content)>20*1024*1024:raise ValueError('oversized secondary feed')
                        from app.services.feed_decoder import decode_response
                        payload=await asyncio.to_thread(decode_fox,response.text) if binding['vendor']=='fox' else await asyncio.to_thread(decode_response,response)
                        cached=(time.monotonic(),payload,datetime.now(timezone.utc));self._cache[url]=cached
                result=parse(cached[1],binding,cached[2])
                if result:
                    if race.office.type != OfficeType.BALLOT_MEASURE:
                        return result
                    def freshness(rows):
                        return (sum(r.votes for r in rows if r.county_fips is None),
                                len({r.county_fips for r in rows if r.county_fips and r.votes}))
                    if selected is None or freshness(result) > freshness(selected):
                        selected = result
                    projected.update(r.candidate_id for r in result if r.county_fips is None and r.network_call)
            except (httpx.HTTPError,ValueError,KeyError,TypeError) as exc:
                self._failures[url]=max(self._failures.get(url,0),time.monotonic()+30)
                LOG.warning('secondary source unavailable for race %s: %s',race.id,type(exc).__name__)
        if selected:
            # A county-rich NBC batch can be uncalled while another reviewed
            # desk has already projected the measure. Preserve the whole vote
            # batch and carry all decisions; conflicting calls fail closed in
            # ballot_measure_calls rather than being silently discarded.
            return [replace(r, network_call=r.candidate_id in projected) if r.county_fips is None else r for r in selected]
        return None


class JointTicketResultsProvider(ResultsProvider):
    GENERAL_ELECTION_READY=True

    def __init__(self,session_factory,source_provider):
        self.session_factory=session_factory;self.source_provider=source_provider

    def covers_state(self,fips):
        return any(b['fips']==fips for b in registry().get('joint_tickets',{}).values())

    async def fetch_results(self,race):
        ticket=registry().get('joint_tickets',{}).get(str(race.id))
        if not ticket or race.election_type!=ElectionType.GENERAL or str(race.election_date)!=DATE:return None
        with self.session_factory() as db:
            source=db.query(Race).options(joinedload(Race.office),joinedload(Race.candidates)).filter(Race.id==ticket['source_race_id']).first()
            if source is None or source.office.state_fips!=race.office.state_fips:return None
            rows=await self.source_provider.fetch_results(source)
        if not rows:return None
        expected=ticket['choices']
        if {str(r.candidate_id) for r in rows if r.county_fips is None}!=set(expected):return None
        return [replace(r,candidate_id=expected[str(r.candidate_id)]['candidate_id'],
            candidate_external_id=expected[str(r.candidate_id)]['db_name'],source_provider=f'joint_ticket:{source.id}') for r in rows if str(r.candidate_id) in expected]
