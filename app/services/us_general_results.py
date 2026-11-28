"""Pinned, free 2026 general results: shared statewide summaries and real local detail.

The registry is built by ingestion.load_us_general_results after a read-only
identity/roster/geography preflight. Search summaries use that positive immutable
election attestation; detail refreshes revalidate it. Editorial winner flags are
never certification. County aggregates are never apportioned to townships.
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import replace
from datetime import datetime, timezone, timedelta
import json
import logging
import math
from pathlib import Path
import re
import time
import unicodedata
import weakref
from functools import lru_cache

import httpx

from app.models.election import ElectionType, OfficeType
from app.services.results_provider import RaceResultRecord, ResultsProvider, REPORTING_BASIS_SOURCE_PROGRESS

LOG = logging.getLogger(__name__)
DATE = "2026-11-03"
CONFIG = Path(__file__).resolve().parents[2] / 'ingestion/civicapi_general_crosswalk.json'
BASE = 'https://civicapi.org/api/v2/race'
_instances = weakref.WeakSet()


class LocalResultsError(ValueError):
    """The national candidate batch is valid, but local detail needs review."""


class PartitionTruncated(ValueError):
    """A large state needs narrower search partitions."""

    def __init__(self, message, rows):
        super().__init__(message)
        self.rows=rows


def name_key(value):
    value = unicodedata.normalize('NFKD', str(value)).casefold()
    return ''.join(c for c in value if c.isalnum() and not unicodedata.combining(c))


def unit_key(value):
    value = re.sub(r'\bsaint\b', 'St', str(value), flags=re.I)
    value = re.sub(r'\b(county|parish|borough|township|town|city)\b', '', str(value), flags=re.I)
    value = re.sub(r'\b(?:state )?house district\b', '', value, flags=re.I)
    key = name_key(value)
    return str(int(key)) if key.isdigit() else key


@lru_cache(maxsize=2)
def _read_registry_file(path, stamp):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def read_registry(path=None):
    path = Path(path or CONFIG)
    if not path.exists():
        return {'races': {}, 'geographies': {}}
    data = _read_registry_file(str(path),path.stat().st_mtime_ns)
    if data.get('election_date') != DATE or data.get('schema_version') != 1:
        raise ValueError('invalid general-results registry')
    return data


def configured_states():
    return {r['fips'] for r in read_registry()['races'].values()}


def pinned_general_office(office):
    registry=read_registry()
    if '_protected_office_keys' not in registry:
        registry['_protected_office_keys']={(b.get('office_id'),b['fips'],b['office_type']) for b in registry['races'].values()}
    return (office.id,office.state_fips,office.type.value) in registry['_protected_office_keys']


def official_contest(race, config, contests):
    binding = read_registry().get('official_contests',{}).get(str(race.id))
    if not binding or str(config.election_id)!=binding.get('election_id') or config.base_url!=binding.get('base_url'):
        return None
    return next((c for c in contests if str(c.get('id'))==binding['contest_id']),None)


def request_local_refresh(race_id):
    """Existing results endpoints can prioritize the viewed race, without UI changes."""
    for provider in list(_instances):
        if provider._loop is not None and not provider._loop.is_closed():
            provider._loop.call_soon_threadsafe(provider._enqueue, str(race_id), True)
    from app.services.live_priority import INSTANCES
    for provider in list(INSTANCES):
        if provider._loop is not None and not provider._loop.is_closed():
            provider._loop.call_soon_threadsafe(provider.request_refresh,race_id)


def runtime_snapshot():
    """Read-only source health; availability never implies all ballots are covered."""
    registry=read_registry()
    providers=[]
    for provider in list(_instances):
        providers.append(dict(bound_contests=len(provider._bindings),
            production_details_validated=len(provider._attested),
            complete_contests=len(provider._complete),
            queued_details=len(provider._queued),requests_started=provider.requests,
            queued_legislative=len(provider._leg_queued),
            quarantined_contests=sorted(provider._blocked),
            recent_errors=dict(list(provider._errors.items())[:100]),
            error_count=len(provider._errors),
            summary_states_cached=sorted(provider._cache),
            retry_after_seconds=max(0,round(provider._backoff_until-time.monotonic(),1))))
    from app.services.live_priority import INSTANCES
    from app.services.live_updater import lane_snapshot
    return dict(election_date=DATE,civicapi_bindings=len(registry['races']),
        live_priority=[p.snapshot() for p in list(INSTANCES)],
        polling_lanes=lane_snapshot(),
        official_rosters=len(registry.get('official_rosters',{})),providers=providers,
        caveat='Source availability only; complete ballot coverage and counted delivery are not certified.')


def resolve_unit(region, geography):
    if region.get('type') not in geography.get('allowed_types', []):
        return None
    fips = str(region.get('fips') or '')
    if fips in geography.get('by_id', {}):
        return fips
    return (geography.get('by_full_name',{}).get(name_key(region.get('name','')))
            or geography.get('by_name', {}).get(unit_key(region.get('name', ''))))


def validate_identity(data, binding, *, summary=False):
    office = data.get('type') if summary else data.get('election_type')
    scope = data.get('election_type') if summary else data.get('election_scope')
    if (data.get('country') != 'US' or data.get('province') != binding['state']
            or str(data.get('election_date', ''))[:10] != DATE
            or data.get('election_name') not in [binding['source_name'],*binding.get('source_name_aliases',[])]
            or office != binding['source_type'] or scope != binding['source_scope']
            or data.get('test_data') is True
            or (not summary and data.get('test_data') is not False)
            or binding.get('test_data') is not False):
        raise ValueError('source election identity/environment changed')
    if summary and str(data.get('id')) != str(binding['source_id']):
        raise ValueError('wrong source contest ID')
    if data.get('is_disputed') is True:
        raise ValueError('source contest disputed; review required')


def records_from_payload(data, binding, *, geography=None, fetched_at=None, summary=False):
    validate_identity(data, binding, summary=summary)
    candidates = data.get('candidates')
    ignored = binding.get('ignored_nonvote_choices', {}) if binding.get('office_type') == OfficeType.BALLOT_MEASURE.value else {}
    if ignored and isinstance(candidates, list):
        for candidate in candidates:
            item = ignored.get(str(candidate.get('candidate_id')))
            if item and (candidate.get('name') != item['name'] or candidate.get('party') != item['party']):
                raise ValueError('reviewed nonvote metadata changed')
        candidates = [c for c in candidates if str(c.get('candidate_id')) not in ignored]
    if not isinstance(candidates, list) or not candidates:
        raise ValueError('source candidate roster missing')
    choices = binding['choices']
    ids = [str(c.get('candidate_id')) for c in candidates]
    if any(isinstance(c.get('candidate_id'),bool) or not str(c.get('candidate_id','')).isdigit()
           or int(c['candidate_id'])<=0 for c in candidates):
        raise ValueError('invalid source candidate ID')
    if len(set(ids)) != len(ids) or set(ids) != set(choices):
        raise ValueError('source candidate IDs changed; roster review required')
    when = fetched_at or datetime.now(timezone.utc)
    published = datetime.fromisoformat(data['last_updated'].replace('Z', '+00:00')) if data.get('last_updated') else None
    if published and (published.tzinfo is None or published > when + timedelta(minutes=10)):
        raise ValueError('invalid source publication time')
    names = {}
    for candidate in candidates:
        choice = choices[str(candidate['candidate_id'])]
        if candidate['name'] != choice['source_name'] or candidate.get('party') != choice['source_party']:
            raise ValueError('source candidate identity changed')
        key = (name_key(candidate['name']), candidate.get('party'))
        if key in names:
            raise ValueError('ambiguous local candidate name')
        names[key] = choice

    def convert(rows, region, progress, statewide=False):
        if ignored:
            rows = [c for c in rows if not any(c.get('name') == item['name'] and c.get('party') == item['party'] for item in ignored.values())]
        progress = float(progress) / 100 if progress is not None else 0.0
        if not math.isfinite(progress) or not 0 <= progress <= 1:
            raise ValueError('invalid source reporting percentage')
        out, seen = [], set()
        for candidate in rows:
            choice = choices[str(candidate['candidate_id'])] if statewide else names.get((name_key(candidate.get('name', '')), candidate.get('party')))
            if choice is None:
                raise ValueError('unmapped local candidate')
            votes, pct = candidate.get('votes'), candidate.get('percent')
            if isinstance(votes, bool) or not isinstance(votes, int) or votes < 0:
                raise ValueError('invalid source vote count')
            if pct is None or not math.isfinite(float(pct)) or not 0 <= float(pct) <= 100:
                raise ValueError('invalid source vote share')
            cid = choice['candidate_id']
            if cid in seen:
                raise ValueError('duplicate candidate in reporting unit')
            seen.add(cid)
            out.append(RaceResultRecord(choice['db_name'], region, votes, float(pct)/100, progress, False, when,
                REPORTING_BASIS_SOURCE_PROGRESS, published, cid, f"civicapi:{binding['source_id']}"))
        if seen != {c['candidate_id'] for c in choices.values()}:
            raise ValueError('incomplete local candidate roster')
        return out

    records = convert(candidates, None, data.get('percent_reporting'), True)
    if not any(r.votes for r in records):
        return None  # do not create fake counted batches from an empty shell
    if summary:
        return records
    regions = data.get('region_results') or {}
    if not isinstance(regions, dict):
        raise ValueError('invalid source local breakdown')
    seen = {}
    for key, region in regions.items():
        unit = binding.get('units', {}).get(str(key))
        if unit is not None:
            if region.get('name') != unit['source_name'] or region.get('type') != unit['source_type']:
                raise LocalResultsError('reporting-unit identity changed')
            db_id = unit['db_id']
        else:
            db_id = resolve_unit(region, geography or {})
        if db_id is None:
            continue  # unmatched real locality stays unshaded; no allocations
        try:
            converted=convert(region.get('candidates', []), db_id, region.get('percent_reporting'))
        except (ValueError,KeyError,TypeError) as exc:
            raise LocalResultsError(str(exc)) from exc
        rollup=bool(unit and unit.get('rollup_group')==db_id)
        if db_id in seen:
            before,prior_rollup=seen[db_id]
            if not (rollup and prior_rollup):
                raise LocalResultsError('duplicate reporting unit would double-count')
            old={r.candidate_id:r for r in before}
            total=sum(r.votes for r in before)+sum(r.votes for r in converted)
            converted=[replace(r,votes=r.votes+old[r.candidate_id].votes,
                vote_pct=(r.votes+old[r.candidate_id].votes)/total if total else 0,
                pct_reporting=min(r.pct_reporting,old[r.candidate_id].pct_reporting)) for r in converted]
        seen[db_id]=(converted,rollup)
    records.extend(row for rows,_ in seen.values() for row in rows)
    return records


class CivicGeneralResultsProvider(ResultsProvider):
    GENERAL_ELECTION_READY = True
    CACHE_TTL_SECONDS = 30.0
    LOCAL_TTL_SECONDS = 30.0
    WORKERS = 4                         # matches the 4-request semaphore and 0.2 s spacing below; two workers left most of that allowance idle (about 0.7 detail reads per second)
    NORMAL_PICKS_PER_LEGISLATIVE = 3    # of every 4 detail reads when both queues wait, 3 go to statewide/federal contests and 1 to a legislative seat

    @staticmethod
    def _startup_rank(office_type):
        return 0 if office_type in {'SENATE','GOVERNOR','HOUSE'} else 2 if office_type in {'STATE_LEG_LOWER','STATE_LEG_UPPER','STATE_HOUSE'} else 1

    # A contest's identity/roster check ("attestation") and "complete" status survive a restart (data/civic_attestation.json): a restart used to re-validate ~6,500 contests (about 10 minutes
    # before any down-ballot race returned data). They are trusted only while the registry file is unchanged, the contest's source id is the same, and the entry is recent.
    ATTEST_TTL_SECONDS = 6 * 3600
    COMPLETE_TTL_SECONDS = 30 * 60.0    # a contest whose detail read showed every unit at 100% is re-read this often instead of every LOCAL_TTL_SECONDS (a recount or correction still arrives)
    STATE_SAVE_SECONDS = 20.0
    STATE_FILE = Path(__file__).resolve().parents[2] / 'data' / 'civic_attestation.json'

    @staticmethod
    def _is_complete(records):
        """The statewide rows are at 99.9% or more, every local row is at 99.5% or more (real finished contests carry a few units at 99.9%: Connecticut's Attorney General has 338 rows at 100% and two
        towns at 99.9%), and the statewide rows carry votes. A contest with towns still well short (Connecticut's Governor has five at 90%) is NOT complete and keeps its fast refresh."""
        if not records or any(r.pct_reporting is None for r in records):
            return False
        statewide = [r for r in records if r.county_fips is None]
        return (any((r.votes or 0) > 0 for r in statewide) and all(r.pct_reporting >= 0.999 for r in statewide)
                and all(r.pct_reporting >= 0.995 for r in records if r.county_fips is not None))

    def _load_state(self):
        try:
            data = json.loads(self._state_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if data.get('version') != 1 or data.get('stamp') != self._stamp:
            return                                                              # the registry changed: every earlier check is void
        now, mono = time.time(), time.monotonic()
        for rid, entry in (data.get('attested') or {}).items():
            binding = self._bindings.get(rid)
            if binding and not binding.get('disabled_reason') and entry.get('source') == str(binding['source_id']) and now - entry.get('at', 0) < self.ATTEST_TTL_SECONDS:
                self._attested[rid] = mono
                self._attest_wall[rid] = (str(binding['source_id']), entry['at'])
        for rid, at in (data.get('complete') or {}).items():
            if rid in self._attested and now - at < self.COMPLETE_TTL_SECONDS:
                self._complete[rid] = at

    def _save_state(self):
        if self._state_path is None:
            return
        payload = dict(version=1, stamp=self._stamp, saved=time.time(),
                       attested={rid: dict(source=src, at=at) for rid, (src, at) in list(self._attest_wall.items()) if rid in self._attested and rid not in self._blocked},
                       complete=dict(self._complete))
        tmp = self._state_path.with_suffix('.tmp')
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload), encoding='utf-8')
            tmp.replace(self._state_path)                                       # atomic: a crash never leaves half a file
            self._state_dirty = False
        except OSError as exc:
            LOG.warning('could not save the civicAPI validation state: %s', type(exc).__name__)

    def __init__(self, http_client=None, config_path=None, persist=False):
        self._http_client, self._owns_http_client = http_client, False
        self._path=Path(config_path or CONFIG)
        self._state_path = self.STATE_FILE if persist else None                # opt-in: tests and one-off instances never touch the real file
        self._attest_wall, self._complete, self._state_dirty, self._state_saved = {}, {}, False, 0.0
        self._stamp=self._path.stat().st_mtime_ns if self._path.exists() else None
        self._registry = read_registry(config_path)
        self._bindings = self._registry['races']
        self._states = {r['fips'] for r in self._bindings.values()}
        self._cache, self._locks, self._local, self._blocked = {}, {}, {}, set()
        self._attested={}
        if self._state_path is not None:
            self._load_state()
        self._state_failures={}
        self._loop = None
        self._workers = []
        self._queue, self._high, self._queued = deque(), deque(), set()
        self._priority_queued=set()
        self._leg_queue, self._leg_queued = deque(), set()
        self._picks=0
        self._wake = asyncio.Event()
        self._semaphore, self._rate_lock = asyncio.Semaphore(4), asyncio.Lock()
        self._next_request = 0.0
        self._backoff_until = 0.0
        self._errors={}
        self.requests=0
        _instances.add(self)

    def covers_state(self, fips):
        self._reload()
        return fips in self._states

    RELOAD_CHECK_SECONDS=2.0

    def _reload(self):
        now=time.monotonic()
        if now-getattr(self,'_reload_checked_at',-1e9)<self.RELOAD_CHECK_SECONDS:return        # covers_state/covers_race ask on every poll for every race: two file-system calls apiece were a measured hotspot
        self._reload_checked_at=now
        stamp=self._path.stat().st_mtime_ns if self._path.exists() else None
        if stamp!=self._stamp:
            registry=read_registry(self._path)
            self._registry,self._bindings=registry,registry['races']
            self._states={b['fips'] for b in self._bindings.values()}
            self._cache.clear();self._local.clear();self._blocked.clear();self._attested.clear();self._state_failures.clear()
            self._attest_wall.clear();self._complete.clear();self._state_dirty=True
            self._stamp=stamp

    def covers_race(self, race):
        self._reload()
        b = self._bindings.get(str(race.id))
        return bool(b and not b.get('disabled_reason') and race.election_type == ElectionType.GENERAL and race.election_date.isoformat() == DATE
                    and b['fips'] == race.office.state_fips and b['office_type'] == race.office.type.value
                    and str(b.get('district') or '') == str(race.office.district or ''))

    def state_legislative_states(self):
        self._reload()
        return frozenset(r['fips'] for r in self._bindings.values() if r['office_type'] in {'STATE_LEG_UPPER','STATE_LEG_LOWER','STATE_HOUSE'})

    def start_background_tasks(self):
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
            self._workers = [asyncio.create_task(self._local_worker()) for _ in range(self.WORKERS)]
            # Pre-count identity checks share the live rate limit and do not write
            # results. Keep the finite manifest queue: core races first, then every other statewide
            # contest (down-ballot offices, ballot measures), then the thousands of legislative seats --
            # a restart used to leave the statewide down-ballot races unserved for hours behind them.
            # Within each tier, contests not yet validated go first: restored (already validated) ones are served at once and only need their county detail refreshed.
            ordered=sorted(self._bindings,key=lambda rid:(self._startup_rank(self._bindings[rid]['office_type']),rid in self._attested))
            for rid in ordered:
                self._enqueue(rid)

    def _client(self):
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=6), follow_redirects=False)
            self._owns_http_client = True
        return self._http_client

    async def _request(self, url, **kwargs):
        async with self._semaphore:
            async with self._rate_lock:
                delay = max(self._next_request, self._backoff_until) - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                self._next_request = time.monotonic() + .2
            self.requests+=1
            response = await (await self._ready_client()).get(url, **kwargs)
            if response.status_code == 429:
                retry = response.headers.get('retry-after', '60')
                self._backoff_until = time.monotonic() + (min(float(retry), 900) if retry.isdigit() else 60)
            response.raise_for_status()
            if len(response.content) > 15*1024*1024:
                raise ValueError('oversized results response')
            from app.services.feed_decoder import decode_response
            return await asyncio.to_thread(decode_response, response)

    async def _state_rows(self, state):
        async with self._locks.setdefault(state, asyncio.Lock()):
            if time.monotonic()<self._state_failures.get(state,0):
                return None
            cached = self._cache.get(state)
            if cached and time.monotonic() - cached[0] < self.CACHE_TTL_SECONDS:
                return cached[1]
            parts = [{'election_type':'General'}, {'election_type':'Statewide'}, {'query':'State House'}, {'query':'State Senate'}]
            if state == 'NE':
                parts.append({'query':'Legislature'})
            if state == 'DC':
                parts.append({'query':'Mayor'})
            async def partition(extra):
                payload = await self._request(BASE+'/search', params=dict(country='US',province=state,startDate=DATE,endDate=DATE,limit=1000,**extra))
                rows = payload.get('races')
                if not isinstance(rows,list) or len({r['id'] for r in rows})!=len(rows):
                    raise ValueError('invalid or repeated source partition')
                if any(r.get('country')!='US' or r.get('province')!=state or str(r.get('election_date',''))[:10]!=DATE for r in rows):
                    raise ValueError('wrong source partition identity')
                if len(rows)>=1000:
                    raise PartitionTruncated('source partition needs narrower filters',rows)
                return rows
            def failure(exc):
                detail=f'HTTP {exc.response.status_code}' if isinstance(exc,httpx.HTTPStatusError) else type(exc).__name__
                LOG.warning('state summary temporarily unavailable for %s: %s',state,detail)
                from app.services import live_ops_metrics
                fips=next((b['fips'] for b in self._bindings.values() if b['state']==state),state)
                live_ops_metrics.record_fetch_error(fips,f'civicAPI state summary: {detail}')
            try:
                # Most states fit one response. Search is appreciably slower than
                # individual detail reads; do not issue four searches needlessly.
                whole=await partition({})
                parts=[whole]
            except PartitionTruncated as truncated:
                responses=await asyncio.gather(*(partition(p) for p in parts),return_exceptions=True)
                parts=[truncated.rows]  # real first-page records remain usable; missing contests use detail
                for response in responses:
                    if isinstance(response,Exception):
                        failure(response)
                        if isinstance(response,PartitionTruncated):parts.append(response.rows)
                    else:
                        parts.append(response)
                if not parts:
                    self._state_failures[state]=max(time.monotonic()+60,self._backoff_until)
                    return None
            except (httpx.HTTPError,ValueError,KeyError,TypeError) as exc:
                self._state_failures[state]=max(time.monotonic()+60,self._backoff_until)
                failure(exc)
                return None
            # Search rows are read only as national summaries below. Local
            # detail is independently attested in _local; retaining every
            # search row's region_results duplicates a very large cache.
            rows = {str(r['id']): {key: value for key, value in r.items() if key != 'region_results'} for part in parts for r in part}
            self._cache[state] = time.monotonic(), rows
            return rows

    def _enqueue(self, race_id, priority=False):
        if race_id not in self._bindings or self._bindings[race_id].get('disabled_reason') or self._loop is None:
            return
        cached = self._local.get(race_id)
        if cached and time.monotonic()-cached[0] < self.LOCAL_TTL_SECONDS:
            return
        finished = self._complete.get(race_id)
        if priority is not True and finished is not None and time.time()-finished < self.COMPLETE_TTL_SECONDS:
            return                                       # every unit already read at 100%: no need to ask again every 30 seconds (an explicit priority refresh still goes through)
        if priority == 'legislative':
            if race_id in self._leg_queued or race_id in self._priority_queued:
                return
            self._leg_queued.add(race_id)
            self._leg_queue.append(race_id)
        elif priority:
            if race_id in self._priority_queued:
                return
            self._priority_queued.add(race_id)
            self._high.append(race_id)
        elif race_id in self._queued:
            return
        else:
            self._queue.append(race_id)
        self._queued.add(race_id)
        self._wake.set()

    def _next_queued(self):
        """The next contest to read in detail. Strict legislative-first starved every statewide down-ballot office and ballot measure behind ~4,500 legislative seats (measured 2026-11-09: 133 of
        203 live statewide races unrefreshed for 2+ days). Statewide/federal contests now get most of the picks; the legislative queue still always makes progress. Caller guarantees one is waiting."""
        self._picks += 1
        if self._high:
            return self._high.popleft()
        if self._queue and (not self._leg_queue or self._picks % (self.NORMAL_PICKS_PER_LEGISLATIVE + 1)):
            return self._queue.popleft()
        return self._leg_queue.popleft() if self._leg_queue else self._queue.popleft()

    async def _local_worker(self):
        while True:
            await self._wake.wait()
            if not self._queue and not self._high and not self._leg_queue:
                self._wake.clear()
                if self._state_dirty and self._state_path is not None:         # idle: persist now, a forced restart skips aclose()
                    self._state_saved = time.monotonic()
                    await asyncio.to_thread(self._save_state)
                continue
            if self._state_dirty and self._state_path is not None and time.monotonic() - self._state_saved > self.STATE_SAVE_SECONDS:
                self._state_saved = time.monotonic()
                await asyncio.to_thread(self._save_state)                      # the validations survive a restart (see ATTEST_TTL_SECONDS)
            rid = self._next_queued()
            self._priority_queued.discard(rid)
            self._leg_queued.discard(rid)
            if rid not in self._queued:
                continue
            self._queued.remove(rid)
            binding = self._bindings.get(rid)
            if binding is None or binding.get('disabled_reason'):
                continue
            try:
                payload = await self._request(BASE+'/'+str(binding['source_id']))
                records = await asyncio.to_thread(records_from_payload, payload, binding, geography=self._registry['geographies'].get(binding['fips'],{}))
                if binding is not self._bindings.get(rid):
                    continue
                previous = self._local.get(rid)
                if records and previous and previous[1]:
                    before, after = previous[1][0].source_published_at, records[0].source_published_at
                    if before and after and after < before:
                        raise ValueError('source publication timestamp regressed')
                self._local[rid] = time.monotonic(), records
                self._attested[rid]=time.monotonic()
                self._attest_wall[rid]=(str(binding['source_id']),time.time())
                if self._is_complete(records):self._complete[rid]=time.time()
                else:self._complete.pop(rid,None)
                self._state_dirty=True
                self._blocked.discard(rid)
                self._errors.pop(rid,None)
            except LocalResultsError as exc:
                national_payload = dict(payload, region_results={})
                self._local[rid] = time.monotonic(), records_from_payload(national_payload,binding)
                self._attested[rid]=time.monotonic()  # national identity/roster passed; only locality detail failed
                self._attest_wall[rid]=(str(binding['source_id']),time.time());self._complete.pop(rid,None);self._state_dirty=True
                self._blocked.discard(rid)
                self._errors[rid]=f'local detail: {exc}'
                LOG.warning('quarantined local detail for source %s: %s',binding['source_id'],exc)
            except (ValueError, KeyError, TypeError) as exc:
                self._blocked.add(rid)
                self._errors[rid]=str(exc)
                LOG.warning('quarantined source contest %s: %s',binding['source_id'],exc)
            except httpx.HTTPError as exc:
                self._errors[rid]=type(exc).__name__
                LOG.warning('local source refresh failed for %s: %s',binding['source_id'],type(exc).__name__)

    async def fetch_results(self, race):
        if not self.covers_race(race):
            return None
        self.start_background_tasks()
        rid = str(race.id)
        binding = self._bindings[rid]
        if binding['office_type'] in {'STATE_LEG_LOWER','STATE_LEG_UPPER'}:
            # Individually attested details already carry district totals. Do
            # not wait on a large state search before returning those totals.
            self._enqueue(rid,'legislative')
            local = self._local.get(rid)
            return local[1] if local and rid in self._attested and rid not in self._blocked else None
        rows = await self._state_rows(binding['state'])
        row = rows.get(str(binding['source_id'])) if rows is not None else None
        if row is None:
            self._enqueue(rid,binding['office_type'] in {'SENATE','GOVERNOR','HOUSE'})
            local=self._local.get(rid)
            # A failed/missing search partition must not discard independently
            # validated detail or give retained counts a new timestamp.
            return local[1] if local and rid in self._attested and rid not in self._blocked else None
        try:
            result = records_from_payload(row,binding,summary=True)
        except (ValueError,KeyError,TypeError) as exc:
            if rid not in self._blocked:
                from app.services import live_ops_metrics
                LOG.warning('quarantined source contest %s: %s',binding['source_id'],exc)
                live_ops_metrics.record_fetch_error(binding['fips'],f'civicAPI source identity/roster: {binding["source_id"]}')
            self._blocked.add(rid)
            return None
        if not result:
            return None
        self._enqueue(rid, rid not in self._attested and binding['office_type'] in {'SENATE','GOVERNOR','HOUSE'})
        if rid in self._blocked or rid not in self._attested:
            return None
        local = self._local.get(rid)
        if local and local[1]:
            # A cumulative statewide summary and older local rows remain separate
            # timestamped levels; never sum either into the other.
            result += [r for r in local[1] if r.county_fips is not None]
        return result

    async def aclose(self):
        for task in self._workers:
            task.cancel()
        await asyncio.gather(*self._workers,return_exceptions=True)
        self._workers.clear()
        if self._state_dirty and self._state_path is not None:
            await asyncio.to_thread(self._save_state)
        _instances.discard(self)
        await super().aclose()


def mapped_official_records(race, records):
    """Exact DB names first, then importer-reviewed source aliases; all or none."""
    active = {c.name:c for c in race.candidates if not c.withdrawn}
    by_id = {c.id:c for c in race.candidates if not c.withdrawn}
    aliases = read_registry().get('official_aliases',{}).get(str(race.id),{})
    out=[]
    for row in records:
        candidate = by_id.get(getattr(row,'candidate_id',None)) or active.get(row.candidate_external_id)
        if candidate is None:
            candidate = by_id.get(aliases.get(row.candidate_external_id))
        if candidate is None:
            normalized = [c for c in active.values() if name_key(c.name)==name_key(row.candidate_external_id)]
            candidate = normalized[0] if len(normalized)==1 else None
        if candidate is None:
            from app.services import live_ops_metrics
            live_ops_metrics.record_unmatched_candidate(race.office.state_fips,row.candidate_external_id)
            return None
        out.append(replace(row,candidate_external_id=candidate.name,candidate_id=candidate.id))
    statewide = {r.candidate_id for r in out if r.county_fips is None}
    if statewide and statewide != set(by_id) and not all((getattr(r,'source_provider',None) or '').startswith('civicapi:') for r in out):
        from app.services.statewide_secondary import permits_batch
        from app.services.official_legislative import permits_batch as permits_legislative
        if permits_batch(race,out) or permits_legislative(race,out):
            return out
        if not _complete_legislative_subset(race,out):return None
        # The feed is complete (100% reporting, shares add to 100%), so a roster candidate it does not list drew no votes: record that as a real zero, which is what lets the
        # leader's lead be measured against everyone on the ballot.
        template = next(r for r in out if r.county_fips is None)
        out.extend(replace(template, candidate_external_id=c.name, candidate_id=c.id, votes=0, vote_pct=0.0) for cid, c in by_id.items() if cid not in statewide)
    return out


def _complete_legislative_subset(race, rows):
    """A state legislative contest whose official feed is complete lists only the candidates who drew votes -- an opponent who got none (a write-in or non-party filer on our roster) is simply absent.
    The rows then ARE the whole count: every statewide row is 100% reporting and the listed shares add to 100%, so nobody missing can have votes. Only for state legislative seats (the all-or-none
    roster check stays for every other office), and only when each listed candidate is one of the race's own active candidates (mapped above)."""
    if race.office.type not in (OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER):
        return False
    national = [r for r in rows if r.county_fips is None]
    return bool(national) and all((r.pct_reporting or 0) >= 1.0 for r in national) and sum(r.vote_pct or 0 for r in national) >= 0.999

