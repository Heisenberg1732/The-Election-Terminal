"""Read-only coverage ledger. Source bindings are availability, not completeness certification."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]


def write_csv(path, rows, fields):
    with path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def report(database, registry_path, output):
    registry = json.loads(Path(registry_path).read_text(encoding='utf-8'))
    db = sqlite3.connect(f'file:{Path(database).resolve().as_posix()}?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    contests = db.execute("""SELECT r.id AS race_id, s.abbr AS state, o.type AS office_type,
        o.district, o.title, o.seat_position, o.term_label, o.seats
        FROM races r JOIN offices o ON o.id=r.office_id JOIN states s ON s.fips=o.state_fips
        WHERE r.election_type='GENERAL' AND r.election_date='2026-11-03'
        ORDER BY s.abbr,o.type,o.district,r.id""").fetchall()
    rows, unmatched, rosters, affiliations = [], [], [], []
    for contest in contests:
        row = dict(contest)
        rid = str(row['race_id'])
        binding = registry['races'].get(rid)
        official = registry.get('official_rosters', {}).get(rid)
        sources = []
        if official:
            sources.append(official['provider'])
        if binding and not binding.get('disabled_reason'):
            sources.append('civicAPI:' + str(binding['source_id']))
        row.update(sources='; '.join(sources),
                   secondary_source_disabled=binding.get('disabled_reason', '') if binding else '',
                   mapped_local_units=len(binding.get('units', {})) if binding else '',
                   status='source_bound_unmeasured_live' if sources else 'requires_review')
        rows.append(row)
        if not sources:
            unmatched.append(row)
        if binding and binding.get('unmatched_db_candidates') and not binding.get('disabled_reason'):
            for cid in binding['unmatched_db_candidates']:
                candidate = db.execute('SELECT id,name,party,withdrawn FROM candidates WHERE id=?', (cid,)).fetchone()
                if candidate:
                    rosters.append(dict(race_id=row['race_id'], state=row['state'],
                        office_type=row['office_type'], source_id=binding['source_id'], **dict(candidate)))
        if binding:
            for review in binding.get('source_party_review',[]):
                affiliations.append(dict(race_id=row['race_id'],state=row['state'],source_id=binding['source_id'],**review))
    db.close()
    fields = ['race_id','state','office_type','district','title','seat_position','term_label','seats',
              'status','sources','secondary_source_disabled','mapped_local_units']
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output/'implemented_contest_coverage.csv', rows, fields)
    write_csv(output/'remaining_unbound_contests.csv', unmatched, fields)
    write_csv(output/'remaining_candidate_review.csv', rosters,
              ['race_id','state','office_type','source_id','id','name','party','withdrawn'])
    write_csv(output/'remaining_source_review.csv', registry['review_required'],
              ['state','source_id','name','reason'])
    write_csv(output/'source_affiliation_review.csv',affiliations,
              ['race_id','state','source_id','candidate_id','db_party','current_source_party'])
    states = []
    for state in sorted({row['state'] for row in rows}):
        group = [row for row in rows if row['state']==state]
        states.append(dict(state=state, loaded_contests=len(group), source_bound=sum(bool(r['sources']) for r in group),
                           needs_review=sum(not r['sources'] for r in group)))
    write_csv(output/'implemented_state_coverage.csv', states,
              ['state','loaded_contests','source_bound','needs_review'])
    summary = dict(generated_utc=datetime.now(timezone.utc).isoformat(),
        election_date=registry['election_date'], loaded_general_contests=len(rows),
        source_bound_contests=len(rows)-len(unmatched), jurisdictions=len(states),
        civicapi_bindings=len(registry['races']), official_rosters=len(registry['official_rosters']),
        remaining_unbound_contests=len(unmatched),
        remaining_unbound_by_office=dict(Counter(row['office_type'] for row in unmatched)),
        roster_review_contests=len({row['race_id'] for row in rosters}),
        source_affiliations_requiring_review=len(affiliations),
        source_review_records=len(registry['review_required']),
        coverage_claim='No independent complete official ballot reconciliation; live counted delivery unmeasured')
    (output/'implementation_coverage.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=ROOT/'data/election.db')
    parser.add_argument('--registry', type=Path, default=ROOT/'ingestion/civicapi_general_crosswalk.json')
    parser.add_argument('--output', type=Path, default=ROOT/'output/audits/us_readiness_2026-11-03')
    args = parser.parse_args()
    report(args.database, args.registry, args.output)
