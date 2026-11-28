"""Supervised live NZ results collector; no model API, subscription or browser.

National results publish before the bounded electorate sweep. Failed, stale or
malformed local files retain their last good individual counts. Poll rebuilding
cannot overwrite this independent artifact.
"""
from __future__ import annotations
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import httpx

from app.services import nz_results_client as source
from app.services.job_registry import jobs
from ingestion.atomic_write import atomic_write_json
from ingestion.batch_log import record_batch

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'app/static/data'
LIVE = DATA / 'nz_live_results.json'
STATUS = ROOT / 'data/nz_results_status.json'
logger = logging.getLogger(__name__)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def accept_revision(new, old):
    if not old:
        return new
    if new['sourceUpdated'] < old['sourceUpdated']:
        raise ValueError('Older source revision rejected')
    # A reset/preview is not evidence that every previously counted vote vanished.
    old_total = old.get('totalVotes', sum(old.get('candidateVotes',{}).values()))
    new_total = new.get('totalVotes', sum(new.get('candidateVotes',{}).values()))
    if old_total > 0 and new_total == 0:
        raise ValueError('Zero reset after positive results rejected')
    return new  # non-zero downward official corrections are deliberately accepted


class Collector:
    def __init__(self, client=None, *, data_dir=DATA, status_path=STATUS, on_change=None):
        self.client = client
        self.on_change = on_change
        self.data_dir, self.status_path = data_dir, status_path
        self.path = data_dir / LIVE.name
        self.last = read_json(self.path, {})
        self.meta = None
        self.cache = {}
        self.slots = asyncio.Semaphore(4)
        self.pace = asyncio.Lock()
        self.next_request = 0.0

    async def get(self, path):
        async with self.slots:
            async with self.pace:
                loop = asyncio.get_running_loop()
                await asyncio.sleep(max(0,self.next_request-loop.time()))
                self.next_request = loop.time()+0.10
            cached = self.cache.get(path)
            headers = {}
            if cached:
                if cached[1]: headers['If-None-Match']=cached[1]
                if cached[2]: headers['If-Modified-Since']=cached[2]
            async with self.client.stream('GET', source.BASE+path, headers=headers) as response:
                if response.status_code == 304 and cached:
                    return cached[0]
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content)>5_000_000: raise ValueError('XML response exceeded size limit')
                body = bytes(content)
                # Do not cache a challenge page or an invalid entity document.
                source.xml_root(body, {'electorates.xml':'electorates','parties.xml':'parties','candidates.xml':'candidates','election.xml':'election','statistics.xml':'statistics'}.get(path,'electorate'))
                self.cache[path]=(body,response.headers.get('etag'),response.headers.get('last-modified'))
                return body

    async def publish(self):
        previous=self.last.get('revision')
        payload = {k:v for k,v in self.last.items() if k not in {'revision','lastSuccess'}}
        self.last['revision'] = hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()[:20]
        await jobs.to_thread('nz_results',atomic_write_json,self.path,self.last)
        if self.on_change and self.last['revision']!=previous:
            await self.on_change({'type':'nz_results_update','revision':self.last['revision']})

    async def refresh(self, now=None):
        now=now or datetime.now(timezone.utc)
        status=dict(lastAttempt=now.isoformat(),source=source.BASE,errors={})
        if self.meta is None:
            files=await asyncio.gather(*(self.get(p) for p in ('electorates.xml','parties.xml','candidates.xml')))
            geo=read_json(self.data_dir/'nz_electorates.geojson')
            self.meta=source.metadata(*files,{f['properties']['name'] for f in geo['features']})
        self.last.update(schemaVersion=1,electionDate='2026-11-07',metadata=self.meta,source=source.BASE)
        national=source.national(await self.get('election.xml'),self.meta,now)
        self.last['national']=accept_revision(national,self.last.get('national'))
        self.last['lastSuccess']=now.isoformat()
        try:
            statistics=source.election_statistics(await self.get('statistics.xml'),now)
            previous=self.last.get('statistics')
            if previous and statistics['sourceUpdated']<previous['sourceUpdated']:
                raise ValueError('Older enrolment revision rejected')
            self.last['statistics']=statistics
        except Exception as exc:
            # Enrolment/estimation trouble must never block actual returns.
            status['errors']['statistics']=f'{type(exc).__name__}: {str(exc)[:160]}'
        if national['available']:
            fingerprint=hashlib.sha256(json.dumps(national['parties'],sort_keys=True).encode()).hexdigest()
            self.last['batches']=await jobs.to_thread('nz_results',record_batch,'nz_2026_party_vote',fingerprint)
        await self.publish()  # do not hold national votes behind 71 detail requests
        locals_=self.last.setdefault('electorates',{})

        async def local(key):
            try:
                item=source.electorate(await self.get(f'e{int(key):02}/e{int(key):02}.xml'),key,self.meta,now)
                locals_[key]=accept_revision(item,locals_.get(key))
            except Exception as exc:
                # CancelledError remains outside Exception: shutdown is prompt.
                status['errors'][key]=f'{type(exc).__name__}: {str(exc)[:160]}'

        tasks=[asyncio.create_task(local(key)) for key in self.meta['electorates']]
        done,pending=await asyncio.wait(tasks,timeout=45)
        if pending:
            for task in pending:task.cancel()
            await asyncio.gather(*pending,return_exceptions=True)
            status['errors']['sweep']='Electorate sweep deadline; last good counts retained'
        self.last['coverage']=dict(expected=71,loaded=len(locals_),reporting=sum(v['available'] for v in locals_.values()),
            failed=len(status['errors']))
        self.last['errors']=status['errors']
        await self.publish()
        status.update(lastSuccess=now.isoformat(),nationalVotes=national['totalVotes'],coverage=self.last['coverage'],revision=self.last['revision'])
        await jobs.to_thread('nz_results',atomic_write_json,self.status_path,status)
        return status


async def run_forever(on_change=None):
    failures=0
    async with httpx.AsyncClient(timeout=httpx.Timeout(10,connect=4),follow_redirects=False,
        headers={'User-Agent':'ElectionTerminal/1.0 (public NZ election results)'}) as client:
        collector=Collector(client,on_change=on_change)
        while True:
            try:
                await collector.refresh()
                failures=0
                wait=15 if datetime.now(timezone.utc)>=source.CLOSE else max(1,min(60,(source.CLOSE-datetime.now(timezone.utc)).total_seconds()))
                if collector.last.get('national',{}).get('reportingPct')==100 and not collector.last.get('errors'):
                    wait=300  # ordinary count complete; keep checking for specials/corrections
                jobs.beat('nz_results',next_in_seconds=wait+50)
            except Exception as exc:
                failures+=1
                wait=min(120,15*2**min(failures-1,3))
                logger.warning('NZ results refresh failed: %s',exc)
                jobs.beat('nz_results',error=exc,next_in_seconds=wait+50)
                await jobs.to_thread('nz_results',atomic_write_json,STATUS,
                    dict(lastAttempt=datetime.now(timezone.utc).isoformat(),lastError=str(exc)[:250],retainingLastGood=True))
            await asyncio.sleep(wait)
