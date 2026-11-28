"""Read-only acceptance checks for the disposable election-night import replay."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3

from app.services.us_general_results import records_from_payload,LocalResultsError

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'output/audits/us_readiness_2026-11-03'


def digest_rows(db,sql):
    digest=hashlib.sha256();count=0
    for row in db.execute(sql):
        digest.update(repr(row).encode('utf-8'));count+=1
    return count,digest.hexdigest()


def verify(database,registry_path,baseline=None):
    registry=json.loads(Path(registry_path).read_text(encoding='utf-8'))
    backup=Path(baseline) if baseline else Path((OUT/'implementation_backup.txt').read_text())/'election.db'
    before=sqlite3.connect(f'file:{backup.as_posix()}?mode=ro',uri=True)
    after=sqlite3.connect(f'file:{Path(database).resolve().as_posix()}?mode=ro',uri=True)
    invariants={}
    for table,where in [('result_snapshots',''),('races',"WHERE id IN (SELECT id FROM races WHERE election_type='PRIMARY')"),
                        ('candidates',"WHERE race_id IN (SELECT id FROM races WHERE election_type='PRIMARY')"),('poll_closes','')]:
        columns=[r[1] for r in before.execute(f'PRAGMA table_info({table})')]
        sql='SELECT '+','.join('"'+c+'"' for c in columns)+' FROM '+table+' '+where+' ORDER BY id'
        a,b=digest_rows(before,sql),digest_rows(after,sql)
        if a!=b:raise AssertionError(f'{table} existing data changed: {a} != {b}')
        invariants[table]=dict(rows=a[0],sha256=a[1],unchanged=True)
    before.close()
    source_ids=[b['source_id'] for b in registry['races'].values()]
    assert len(source_ids)==len(set(source_ids))
    for rid,binding in registry['races'].items():
        row=after.execute('SELECT o.state_fips,o.type,o.district,r.election_type,r.election_date FROM races r JOIN offices o ON o.id=r.office_id WHERE r.id=?',(rid,)).fetchone()
        assert row==(binding['fips'],binding['office_type'],binding['district'],'GENERAL','2026-11-03'),(rid,row)
        for choice in binding['choices'].values():
            row=after.execute('SELECT race_id,name FROM candidates WHERE id=?',(choice['candidate_id'],)).fetchone()
            assert row==(int(rid),choice['db_name'])
        allowed=set(registry['geographies'][binding['fips']]['by_id'])
        assert all(unit['db_id'] in allowed for unit in binding['units'].values())
    summary=dict(registry_contests=len(registry['races']),jurisdictions=len({b['state'] for b in registry['races'].values()}),
        loaded_general=after.execute("SELECT count(*) FROM races WHERE election_type='GENERAL' AND election_date='2026-11-03'").fetchone()[0],
        official_rosters=len(registry['official_rosters']),review_required=registry['review_required'],
        source_offices=dict(Counter(b['office_type'] for b in registry['races'].values())),data_integrity=invariants)
    metadata_ok=local_ok=0;local_issues=[];global_issues=[]
    for rid,binding in registry['races'].items():
        payload=json.loads((OUT/binding.get('detail_archive',f"source_details/{binding['source_id']}.json")).read_text(encoding='utf-8'))
        try:
            assert records_from_payload(payload,binding,geography=registry['geographies'][binding['fips']]) is None
            metadata_ok+=1
            # Synthetic counts stay IN MEMORY ONLY. They exercise actual archived
            # locality rosters without inserting fictional votes anywhere.
            for candidate in payload['candidates']:
                candidate['votes']=1;candidate['percent']=100/len(payload['candidates'])
            rows=records_from_payload(payload,binding,geography=registry['geographies'][binding['fips']])
            assert rows and all(not r.is_final for r in rows)
            assert len({(r.county_fips,r.candidate_id) for r in rows})==len(rows)
            local_ok+=1
        except LocalResultsError as exc:
            local_issues.append(dict(race_id=rid,source_id=binding['source_id'],state=binding['state'],error=str(exc)))
        except (AssertionError,ValueError,KeyError,TypeError) as exc:
            global_issues.append(dict(race_id=rid,source_id=binding['source_id'],state=binding['state'],error=str(exc)))
    summary.update(empty_payloads_verified=metadata_ok,local_payloads_exercised=local_ok,
                   local_payload_review=local_issues,global_payload_failures=global_issues)
    after.close()
    (OUT/'replay_acceptance.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k not in ('review_required','data_integrity','local_payload_review','global_payload_failures')},indent=2))
    print('Local review:',len(local_issues),'Global failures:',len(global_issues))
    if global_issues:raise AssertionError('source parser acceptance failed; see replay_acceptance.json')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--database',required=True);parser.add_argument('--registry',required=True)
    parser.add_argument('--baseline',help='SQLite backup immediately before this import')
    args=parser.parse_args();verify(args.database,args.registry,args.baseline)
