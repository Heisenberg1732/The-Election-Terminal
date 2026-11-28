"""Version current source roster changes; never writes application data or votes.

Fetch shared, complete state partitions, then individually revalidate only changed
contests against the same dated production detail endpoint. The general importer
and disposable replay remain separate required steps. Original archives remain.
"""
import asyncio
import argparse
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import httpx

from app.services.us_general_results import CivicGeneralResultsProvider,BASE,records_from_payload,validate_identity
from ingestion.load_us_general_results import AUDIT


async def refresh():
    provider=CivicGeneralResultsProvider()
    manifest=AUDIT/'current_roster_details.json'
    updates=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    archive=AUDIT/'current_source_details'
    archive.mkdir(exist_ok=True)
    states=sorted({b['state'] for b in provider._bindings.values()})
    sem=asyncio.Semaphore(4)
    async def state(state):
        async with sem:
            rows=await provider._state_rows(state)
            print(state,'catalog rows',len(rows) if rows is not None else 'unavailable',flush=True)
            return state,rows
    issues=[];checked=0;changed=0;zero_counts=True
    try:
        partitions=dict(await asyncio.gather(*(state(s) for s in states)))
        for rid,binding in provider._bindings.items():
            rows=partitions[binding['state']]
            row=rows.get(str(binding['source_id'])) if rows else None
            if row is None:
                issues.append(dict(race_id=rid,state=binding['state'],reason='partition_or_pinned_contest_unavailable'))
                continue
            try:
                validate_identity(row,binding,summary=True)
                old={(key,c['source_name'],c['source_party']) for key,c in binding['choices'].items()}
                current={(str(c['candidate_id']),c['name'],c.get('party')) for c in row['candidates']}
                checked+=1
                if old==current:continue
                detail=await provider._request(BASE+'/'+str(binding['source_id']))
                validate_identity(detail,binding)
                choices={str(c['candidate_id']):dict(candidate_id=n,db_name=c['name'],source_name=c['name'],source_party=c.get('party'))
                         for n,c in enumerate(detail['candidates'],1)}
                if len(choices)!=len(detail['candidates']):raise ValueError('duplicate current candidate ID')
                temporary={**binding,'choices':choices,'units':{}}
                records_from_payload(detail,temporary)  # validate real identity/count/roster structure, never store votes
                if any(c.get('votes',0) for c in detail['candidates']):zero_counts=False
                raw=json.dumps(detail,ensure_ascii=False).encode('utf-8')
                digest=hashlib.sha256(raw).hexdigest()
                relative=f"current_source_details/{binding['source_id']}_{digest[:12]}.json"
                (AUDIT/relative).write_bytes(raw)
                updates[str(binding['source_id'])]=dict(file=relative,sha256=digest,
                    fetched_utc=datetime.now(timezone.utc).isoformat(),race_id=rid,
                    source_url=BASE+'/'+str(binding['source_id']),reason='current_roster_differs_from_pinned_archive')
                changed+=1
                if changed%25==0:print('Changed production details validated:',changed,flush=True)
            except (ValueError,KeyError,TypeError,httpx.HTTPError) as exc:
                issues.append(dict(race_id=rid,state=binding['state'],reason=str(exc)))
        temp=manifest.with_suffix('.tmp')
        temp.write_text(json.dumps(updates,indent=2),encoding='utf-8');temp.replace(manifest)
        report=dict(checked_utc=datetime.now(timezone.utc).isoformat(),state_partitions_available=sum(v is not None for v in partitions.values()),
                    jurisdictions=len(states),contests_checked=checked,changed_details_revalidated=changed,
                    changed_details_have_zero_votes=zero_counts,issues=issues)
        (AUDIT/'current_roster_refresh.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps({k:v for k,v in report.items() if k!='issues'},indent=2));print('Review issues:',len(issues))
    finally:
        await provider.aclose()


async def retry_unavailable():
    """Use exact detail IDs where a shared catalog timed out or omitted a row."""
    provider=CivicGeneralResultsProvider()
    prior=json.loads((AUDIT/'current_roster_refresh.json').read_text(encoding='utf-8'))
    manifest=AUDIT/'current_roster_details.json'
    updates=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    pending=deque(sorted({str(i['race_id']) for i in prior['issues']}))
    issues=[];verified=0;zero_counts=True
    async def worker():
        nonlocal verified,zero_counts
        while pending:
            rid=pending.popleft();binding=provider._bindings[rid]
            try:
                detail=await provider._request(BASE+'/'+str(binding['source_id']))
                validate_identity(detail,binding)
                choices={str(c['candidate_id']):dict(candidate_id=n,db_name=c['name'],source_name=c['name'],source_party=c.get('party'))
                         for n,c in enumerate(detail['candidates'],1)}
                if len(choices)!=len(detail['candidates']):raise ValueError('duplicate source choice ID')
                records_from_payload(detail,{**binding,'choices':choices,'units':{}})
                if any(c.get('votes',0) for c in detail['candidates']):zero_counts=False
                raw=json.dumps(detail,ensure_ascii=False).encode('utf-8')
                digest=hashlib.sha256(raw).hexdigest()
                relative=f"current_source_details/{binding['source_id']}_{digest[:12]}.json"
                (AUDIT/relative).write_bytes(raw)
                updates[str(binding['source_id'])]=dict(file=relative,sha256=digest,
                    fetched_utc=datetime.now(timezone.utc).isoformat(),race_id=rid,
                    source_url=BASE+'/'+str(binding['source_id']),reason='exact_detail_after_catalog_unavailable')
                verified+=1
                if verified%100==0:print('Exact production details validated:',verified,flush=True)
            except (ValueError,KeyError,TypeError,httpx.HTTPError) as exc:
                issues.append(dict(race_id=rid,state=binding['state'],source_id=binding['source_id'],reason=str(exc) or type(exc).__name__))
    try:
        await asyncio.gather(*(worker() for _ in range(4)))
        temp=manifest.with_suffix('.tmp');temp.write_text(json.dumps(updates,indent=2),encoding='utf-8');temp.replace(manifest)
        report=dict(checked_utc=datetime.now(timezone.utc).isoformat(),retried=len({str(i['race_id']) for i in prior['issues']}),
                    production_details_validated=verified,details_have_zero_votes=zero_counts,issues=issues)
        (AUDIT/'current_roster_retry.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps({k:v for k,v in report.items() if k!='issues'},indent=2));print('Remaining review issues:',len(issues))
    finally:await provider.aclose()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--retry-unavailable',action='store_true')
    args=parser.parse_args()
    asyncio.run(retry_unavailable() if args.retry_unavailable else refresh())
