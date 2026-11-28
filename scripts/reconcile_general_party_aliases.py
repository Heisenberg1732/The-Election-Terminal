"""Restore original IDs for exact-name/party aliases introduced by this deployment.

Only candidates absent from the explicit predeployment backup can be retired.
No rows, portraits, results or historical candidates are deleted. Run on a copy
first and inspect the JSON ledger. Never merge approximate names or parties.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sqlite3

from app.services.us_general_results import name_key
from ingestion.load_us_general_results import party_code


def reconcile(database, baseline, ledger):
    before=sqlite3.connect(f'file:{Path(baseline).resolve().as_posix()}?mode=ro',uri=True)
    db=sqlite3.connect(database)
    before.row_factory=db.row_factory=sqlite3.Row
    originals=defaultdict(list)
    all_original_ids={r[0] for r in before.execute('SELECT id FROM candidates')}
    for candidate in before.execute("""SELECT c.* FROM candidates c JOIN races r ON c.race_id=r.id
        WHERE r.election_type='GENERAL' AND r.election_date='2026-11-03' AND c.withdrawn=0"""):
        originals[(candidate['race_id'],name_key(candidate['name']),party_code(candidate['party']))].append(candidate)
    added=defaultdict(list)
    for candidate in db.execute("""SELECT c.* FROM candidates c JOIN races r ON c.race_id=r.id
        WHERE r.election_type='GENERAL' AND r.election_date='2026-11-03' AND c.withdrawn=0"""):
        if candidate['id'] not in all_original_ids:
            added[(candidate['race_id'],name_key(candidate['name']),party_code(candidate['party']))].append(candidate)
    changes=[]
    try:
        for key,duplicates in added.items():
            if len(originals.get(key,[]))!=1:
                continue
            original=originals[key][0]
            for duplicate in duplicates:
                if db.execute('SELECT 1 FROM result_snapshots WHERE candidate_id=? LIMIT 1',(duplicate['id'],)).fetchone():
                    raise ValueError(f'Candidate {duplicate["id"]} already has results; manual reference migration required')
            db.execute('UPDATE candidates SET withdrawn=0 WHERE id=?',(original['id'],))
            for duplicate in duplicates:
                db.execute('UPDATE candidates SET withdrawn=1 WHERE id=?',(duplicate['id'],))
            changes.append(dict(race_id=key[0],original_id=original['id'],name=original['name'],
                                retired_deployment_only_ids=[c['id'] for c in duplicates]))
        db.commit()
    except BaseException:
        db.rollback();raise
    finally:
        db.close();before.close()
    Path(ledger).write_text(json.dumps(changes,indent=2),encoding='utf-8')
    print(f'Preserved original IDs for {len(changes)} exact candidate identities; no rows deleted.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,required=True)
    parser.add_argument('--baseline',type=Path,required=True)
    parser.add_argument('--ledger',type=Path,required=True)
    args=parser.parse_args()
    reconcile(args.database,args.baseline,args.ledger)
