"""Low-latency election-night totals; slow enrichment never blocks a batch.

NBC publishes a national House/Senate/governor feed used by its own pages.
Read those shared payloads instead of hundreds of individual district pages.
Only existing reviewed choices are accepted. Local detail and certification
continue through the original provider chain on a bounded background queue.
"""
from __future__ import annotations

import asyncio
import hashlib
from collections import deque
from dataclasses import replace
from datetime import datetime, timezone
import logging
import re
import time
import weakref
from types import SimpleNamespace

import httpx
from app.services.feed_decoder import decode_response
from app.services import runoff_network_call

from app.models.election import ElectionType, OfficeType, STATE_LEGISLATIVE_OFFICE_TYPES
from app.services.results_provider import CompositeResultsProvider, ResultsProvider
from app.services.statewide_secondary import registry, parse
from app.services.us_general_results import name_key
from app.services.vote_history import certified_complete

LOG = logging.getLogger(__name__)
INSTANCES = weakref.WeakSet()
BULK_URLS = {kind: 'https://www.nbcnews.com/firecracker/api/v2/national-results/2026-elections/'+slug+'-results'
    for kind, slug in [('HOUSE','house'),('SENATE','senate'),('GOVERNOR','governor')]}
OFFICE_CODES = {'HOUSE':'H', 'SENATE':'S', 'GOVERNOR':'G'}


def _party(value):
    key = str(value or '').strip().casefold()
    return {'rep':'gop','republican':'gop','democratic':'dem','oth':'other',
        'independent':'ind','libertarian':'lib','green':'grn','nonpartisan':'np'}.get(key,key)


def _read_copy(obj):
    if obj is None: return None
    names = obj.__mapper__.column_attrs.keys() if hasattr(obj,'__mapper__') else [k for k in vars(obj) if not k.startswith('_')]
    return SimpleNamespace(**{name:getattr(obj,name) for name in names})


def detached_race(race):
    """Background HTTP work must never lazy-load from the writer's Session."""
    clone = _read_copy(race); clone.office = _read_copy(race.office)
    clone.office.state = _read_copy(getattr(race.office,'state',None))
    clone.candidates = [_read_copy(c) for c in getattr(race,'candidates',[])]
    for candidate in clone.candidates: candidate.race = clone
    return clone


def bulk_records(data, binding, fetched_at):
    """Adapt only a fully matching current general contest, never a teaser/call."""
    kind = binding['office_type']
    if (kind not in OFFICE_CODES or str(data.get('electionSeason')) != '2026'
        or data.get('electionType') != 'general' or data.get('electionDate') != '2026-11-03'
        or data.get('officeCode') != OFFICE_CODES[kind] or data.get('enableLivePreview') is True):
        raise ValueError('wrong national NBC election environment')
    if kind == 'HOUSE':
        match = re.fullmatch(r'2026-11-03~([A-Z]{2})(\d{3})~H', binding['source_id'])
        if not match or match[1] != binding['state']:
            return None
        key = str(binding['fips']).zfill(2)+str(int(match[2])).zfill(2)
    else:
        if binding['source_id'] != f'2026-11-03~{binding["state"]}~{OFFICE_CODES[kind]}':
            return None
        key = binding['state']
    entry = (data.get('mapData') or {}).get(key)
    if not entry:
        return None
    row = entry.get('tooltip') or {}
    if entry.get('stateCode') != binding['state'] or row.get('electionTypeCode') != 'G' or row.get('officeCode') != OFFICE_CODES[kind]:
        raise ValueError('wrong national NBC race identity/stage')
    expected = binding['choices']
    candidates = []
    used = set()
    for choice in row.get('candidates') or []:
        actual_party = _party(choice.get('party'))
        matches = [(code,c) for code,c in expected.items()
            if name_key(choice.get('name')) in {name_key(c['source_name']), name_key(c['db_name'])}
            and (_party(c['source_party']) == actual_party
                 or _party(c['source_party']) == 'other' and actual_party and actual_party not in {'dem','gop'})]
        if len(matches) != 1 or matches[0][0] in used:
            raise ValueError('national NBC roster needs review')
        code, pinned = matches[0]; used.add(code)
        candidates.append(dict(code=code,name=pinned['source_name'],party=pinned['source_party'],votes=choice.get('votes'),isWinner=choice.get('isWinner')))   # isWinner: NBC's projected-winner flag, carried so the call is accepted (live_updater, NETWORK_PROJECTION)
    if used != set(expected):
        raise ValueError('national NBC roster is incomplete')
    summary = dict(raceId=binding['source_id'],officeName=binding['source_name'],electionTypeCode='G',
        percentIn=row.get('percentIn'),votes=row.get('totalVote'),candidates=candidates)
    payload = dict(electionSeason='2026',electionType='general',stateAbbr=binding['state'],
        currentTime=row.get('currentTime') or data.get('currentTime'),
        races=[dict(summary=summary,electionDate=data['electionDate'])])
    # [] distinguishes an identity-checked zero-vote feed from an unsupported
    # contest (None). Don't download hundreds of detail pages just to recheck 0.
    return parse(payload,binding,fetched_at) or []


class LivePriorityResultsProvider(CompositeResultsProvider):
    GENERAL_ELECTION_READY = True
    supports_fast_lane = True
    BULK_TTL = 4.0  # below the five-second cycle, so fetch duration doesn't make checks slip to ten seconds
    ENRICHMENT_TTL = 30.0

    def __init__(self, primary, secondary, http_client=None):
        super().__init__([primary])
        self.primary, self.secondary = primary, secondary
        self._http_client = http_client; self._owns_http_client = False
        self._bulk = {}; self._locks = {}; self._blocked = {}; self._errors = {}; self._validators = {}
        self._bulk_digests = {}
        self._enriched = {}; self._checked = {}; self._queue = deque(); self._queued = set(); self._busy = set()
        self._workers = []; self._wake = asyncio.Event(); self._loop = None
        self.requests = 0
        INSTANCES.add(self)

    def covers_state(self, fips): return self.primary.covers_state(fips)
    def covers_race(self, race): return self.primary.covers_race(race)
    def state_legislative_states(self): return self.primary.state_legislative_states()

    def start_background_tasks(self):
        self.primary.start_background_tasks()
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
            self._workers = [asyncio.create_task(self._worker()) for _ in range(12)]

    def request_refresh(self, race_id):
        # Existing request handlers also prioritize local-detail work for the
        # race actually being viewed, without increasing the source rate limit.
        for index,(rid,race) in enumerate(self._queue):
            if rid == str(race_id):
                del self._queue[index]; self._queue.appendleft((rid,race)); break

    def _enqueue(self, race):
        rid = str(race.id)
        if rid in self._queued or rid in self._busy or time.monotonic()-self._checked.get(rid,float('-inf')) < self.ENRICHMENT_TTL:
            return
        self._queue.append((rid,detached_race(race))); self._queued.add(rid); self._wake.set()

    async def _worker(self):
        while True:
            await self._wake.wait()
            if not self._queue:
                self._wake.clear(); continue
            rid,race = self._queue.popleft(); self._queued.discard(rid); self._busy.add(rid)
            try:
                rows = None
                # A race whose registered NBC page lists its counties/towns gets its local detail straight from that page (cached, one request): the full provider chain asks the slow
                # civicapi.org first, whose time-outs left ~500 races queued behind four workers (election night 2026-11-03: counties unshaded for minutes).
                if any(b['vendor'] == 'nbc' and b.get('units') for b in registry()['races'].get(rid, [])):
                    rows = await asyncio.wait_for(self.secondary.fetch_results(race),timeout=15)
                if not rows:
                    rows = await asyncio.wait_for(self.primary.fetch_results(race),timeout=15)
                if rows: self._enriched[rid] = rows
                self._errors.pop(rid,None)
            except asyncio.CancelledError: raise
            except Exception as exc:
                self._errors[rid] = f'{type(exc).__name__}: {str(exc)[:120]}'
                LOG.debug('background results enrichment %s: %s',rid,type(exc).__name__)
            finally:
                self._busy.discard(rid); self._checked[rid] = time.monotonic()

    async def _national(self, kind):
        async with self._locks.setdefault(kind,asyncio.Lock()):
            if time.monotonic() < self._blocked.get(kind,0): return None
            cached = self._bulk.get(kind)
            if cached and time.monotonic()-cached[0] < self.BULK_TTL: return cached[1:]
            if self._http_client is None:
                if not hasattr(self, '_client_init_lock'):
                    self._client_init_lock = asyncio.Lock()
                async with self._client_init_lock:
                    if self._http_client is None:
                        self._http_client = await asyncio.to_thread(httpx.AsyncClient, timeout=httpx.Timeout(8,connect=4),follow_redirects=False)
                        self._owns_http_client = True
            try:
                self.requests += 1
                response = await self._http_client.get(BULK_URLS[kind],headers=self._validators.get(kind,{}))
                if response.status_code == 304 and cached:
                    self._bulk[kind] = (time.monotonic(),cached[1],cached[2])
                    return cached[1:]
                if response.status_code == 429:
                    retry = response.headers.get('retry-after','30')
                    self._blocked[kind] = time.monotonic() + (min(int(retry),900) if retry.isdigit() else 30)
                response.raise_for_status()
                if len(response.content)>20*1024*1024: raise ValueError('oversized national response')
                # Some public feeds send unchanged bodies with 200 instead
                # of honoring validators. Keep checking at the same cadence,
                # but do not repeatedly decode their multi-megabyte JSON.
                digest = await asyncio.to_thread(hashlib.sha256, response.content)
                digest = digest.digest()
                payload = cached[1] if cached and self._bulk_digests.get(kind) == digest else await asyncio.to_thread(decode_response, response)
                when = datetime.now(timezone.utc)
                self._validators[kind] = {request:response.headers[header] for request,header in
                    [('If-None-Match','etag'),('If-Modified-Since','last-modified')] if response.headers.get(header)}
                self._bulk[kind] = (time.monotonic(),payload,when)
                self._bulk_digests[kind] = digest
                self._errors.pop(kind,None)
                return payload,when
            except (httpx.HTTPError,ValueError) as exc:
                self._blocked[kind] = max(self._blocked.get(kind,0),time.monotonic()+10)
                self._errors[kind] = type(exc).__name__
                return None

    async def fetch_results(self, race):
        if race.office.type == OfficeType.BALLOT_MEASURE and self.secondary.covers_race(race):
            # Official/Civic locality returns and a news desk's statewide
            # decision serve different purposes. Keep the primary batch intact
            # and carry the validated decision even when No has fewer votes
            # (a supermajority amendment can fail with a Yes plurality).
            result = await self.primary.fetch_results(race)
            network = await self.secondary.fetch_results(race)
            if not result:
                return network
            projected = {r.candidate_id for r in network or [] if r.county_fips is None and r.network_call}
            return [replace(r, network_call=r.candidate_id in projected) if r.county_fips is None else r for r in result]
        if race.office.state_fips == '13' and race.election_type == ElectionType.GENERAL:
            from app.services.results_provider import GeorgiaResultsProvider
            provider=next((p for p in getattr(self.primary,'providers',[]) if isinstance(p,GeorgiaResultsProvider)),None)
            if provider is not None:
                try:
                    official=await provider.fetch_results(race)
                except (httpx.HTTPError,ValueError,KeyError,TypeError):
                    official=None
                if official:
                    # Keep a verified network call when the official count has
                    # the same winner. Complete official batches stay coherent.
                    fallback=await self._fetch_fast_lane(race)
                    winners={r.candidate_id for r in fallback or [] if r.network_call and r.county_fips is None}
                    statewide=[r for r in official if r.county_fips is None]
                    top=max((r.votes for r in statewide),default=0)
                    leaders=[r for r in statewide if r.votes==top]
                    if len(leaders)==1 and leaders[0].candidate_id in winners:
                        official=[replace(r,network_call=True) if r.county_fips is None and r.candidate_id==leaders[0].candidate_id else r for r in official]
                    return official
        result = await self._fetch_fast_lane(race)
        return await self._with_alaska_districts(race, result)

    async def _with_alaska_districts(self, race, result):
        """Alaska's statewide general races are drawn by State House district, which NBC's Alaska pages do not carry votes for (every district reads 0); the state's own results file
        (AlaskaResultsProvider, official precinct rows attributed to districts) does. Its district rows replace NBC's empty ones; the statewide rows stay whichever feed counted more,
        and NBC's race call travels with the candidate it projected."""
        if (race.election_type != ElectionType.GENERAL or race.office.state_fips != "02"
                or race.office.type not in (OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR)):
            return result
        from app.services.results_provider import AlaskaResultsProvider, _counted_votes
        alaska = next((p for p in self.primary.providers if isinstance(p, AlaskaResultsProvider)), None)
        if alaska is None:
            return result
        try:
            official = await alaska.fetch_results(race)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return result
        by_name = {c.name: c for c in race.candidates if not c.withdrawn}
        official = [replace(r, candidate_id=by_name[r.candidate_external_id].id) for r in official or [] if r.candidate_external_id in by_name]
        districts = [r for r in official if r.county_fips is not None and (r.votes or 0) >= 0]
        if not districts:
            return result
        result = result or []
        own = [r for r in official if r.county_fips is None]
        statewide = own if own and _counted_votes(own) > _counted_votes([r for r in result if r.county_fips is None]) else [r for r in result if r.county_fips is None]
        projected = {r.candidate_id for r in result if r.network_call and r.county_fips is None and r.candidate_id is not None}
        statewide = [replace(r, network_call=True) if r.candidate_id in projected else r for r in statewide]
        units = {r.county_fips for r in districts}
        return statewide + districts + [r for r in result if r.county_fips is not None and r.county_fips not in units]

    async def _fetch_fast_lane(self, race):
        # National NBC bulk payloads and the pinned secondary registry cover
        # November 3 only. December runoffs/specials use their own date-scoped
        # providers immediately, without waiting for a background enrichment.
        if race.election_date is None or race.election_date.isoformat() != '2026-11-03':
            return await self._with_runoff_call(race, await self.primary.fetch_results(race))
        if race.election_type != ElectionType.GENERAL or race.office.type in STATE_LEGISLATIVE_OFFICE_TYPES or race.office.type == OfficeType.STATE_HOUSE:  # Alaska's State House districts have their own state feed (AlaskaResultsProvider)
            return await self.primary.fetch_results(race)
        self.start_background_tasks(); self._enqueue(race)
        core = self._enriched.get(str(race.id)) or []
        national = [r for r in core if r.county_fips is None]
        if certified_complete(national): return core
        result = None
        for binding in registry()['races'].get(str(race.id),[]):
            if binding['vendor'] != 'nbc' or binding['office_type'] not in BULK_URLS: continue
            if binding['fips'] != race.office.state_fips or binding['office_type'] != race.office.type.value: continue
            cached = await self._national(binding['office_type'])
            if cached:
                try: result = bulk_records(cached[0],binding,cached[1])
                except (ValueError,KeyError,TypeError): pass  # pinned detail/primary can still serve this exact race
            if result is not None: break
        if result == []: return core or None
        if result is None: result = await self.secondary.fetch_results(race)
        if not result: return core or None
        # New Mexico's own county-level official feed (new_mexico_client) supersedes a statewide-only secondary row set (e.g. Fox's ballot-measure totals at 98.46% for a contest the state shows at
        # 100% of precincts) whenever it carries at least as many counted votes: the secondary would otherwise sit in front of the official, better-documented numbers.
        def statewide_votes(rows): return sum(r.votes or 0 for r in rows if r.county_fips is None)
        if any((r.source_provider or '').startswith('nm_sos:') for r in national) and statewide_votes(core) >= statewide_votes(result): return core
        # Native local observations remain independently timestamped. Never
        # replace a source's complete local tally with rows from another source.
        units = {r.county_fips for r in result if r.county_fips is not None}
        return result + [r for r in core if r.county_fips is not None and r.county_fips not in units]

    async def _with_runoff_call(self, race, records):
        """A December House runoff takes NBC's projection the way November 3 did (runoff_network_call)."""
        if not records or not runoff_network_call.applies(race):
            return records
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(8, connect=4), follow_redirects=False)
            self._owns_http_client = True
        return await runoff_network_call.with_call(race, records, self._http_client)

    def snapshot(self):
        return dict(national_requests=self.requests,national_cache_ttl_seconds=self.BULK_TTL,bulk_cache_age_seconds={k:round(time.monotonic()-v[0],1) for k,v in self._bulk.items()},
            enrichment_queued=len(self._queue),enrichment_in_flight=len(self._busy),errors=dict(list(self._errors.items())[-30:]))

    async def aclose(self):
        for task in self._workers: task.cancel()
        await asyncio.gather(*self._workers,return_exceptions=True)
        self._workers.clear(); INSTANCES.discard(self)
        await self.primary.aclose()
        await ResultsProvider.aclose(self)
