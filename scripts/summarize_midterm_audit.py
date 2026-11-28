"""Build audit evidence only. Reads SQLite in read-only mode; never publishes results."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import json
from pathlib import Path
import sqlite3

from scripts.us_general_identity import classify, name_key

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output/audits/us_readiness_2026-11-03'


def write_csv(name, rows):
    if not rows:
        return
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    baseline = json.loads((OUT / 'inventory_before.json').read_text(encoding='utf-8'))
    registry = json.loads((ROOT / 'ingestion/us_2026_results_sources.json').read_text(encoding='utf-8'))
    states = {r['abbr']: r for r in registry['jurisdictions']}
    records, excluded, geometries, reasons = [], [], {}, Counter()
    for abbr, state in states.items():
        core = json.loads((OUT / f'civic_core_{abbr}.json').read_text(encoding='utf-8'))
        rows = {r['id']: r for r in core['races']}
        broad = json.loads((OUT / f'civic_all_{abbr}.json').read_text(encoding='utf-8'))
        if broad['complete_pagination']:
            rows.update({r['id']: r for r in broad['races']})
        for row in rows.values():
            target, reason = classify(row, state, geometries)
            # Preserve all ambiguous statewide items for review, including judicial,
            # boards, and district-elected commissions. Their taxonomy alone is
            # insufficient to decide whether the user-requested statewide scope applies.
            review = reason == 'legislative_district_unresolved' or (
                reason == 'outside_requested_scope' and (row.get('election_type') == 'Statewide'
                or (abbr == 'DC' and row.get('type') == 'City Council')))
            reasons[reason] += 1
            record = dict(state=abbr, fips=state['fips'], source=row, reason=reason,
                          target=target or {'office_type': 'AUDIT_REVIEW', 'district': row.get('district')})
            (records if target or review else excluded).append(record)
    records.sort(key=lambda r: (r['state'], r['source']['type'], r['source']['election_name'], r['source']['id']))
    assert len(records) == len({r['source']['id'] for r in records})
    district_groups = defaultdict(list)
    for record in records:
        t = record['target']
        if t['office_type'].startswith('STATE_'):
            district_groups[(record['state'], t['office_type'], t.get('district'))].append(record)
    for group in district_groups.values():
        if len(group) > 1:
            for record in group:
                reasons[record['reason']] -= 1
                record['reason'] = 'seat_position_or_term_unresolved'
                reasons[record['reason']] += 1
    (OUT / 'classified_inventory.json').write_text(json.dumps(dict(records=records, reasons=dict(reasons),
        unresolved=[r for r in records if r['reason'] != 'mapped_identity']), indent=2, ensure_ascii=False), encoding='utf-8')

    db = sqlite3.connect(f"file:{(ROOT / 'data/election.db').as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    candidates = defaultdict(list)
    for row in db.execute('SELECT id,race_id,name,party FROM candidates WHERE withdrawn=0'):
        candidates[row['race_id']].append(dict(row))
    db.close()
    details = {r['source_id']: r for r in json.loads((OUT / 'detail_preflight.json').read_text())} if (OUT / 'detail_preflight.json').exists() else {}
    baseline_states = {s['abbr']: s for s in baseline['jurisdictions']}
    matched_db, matrix, source_counts = set(), [], Counter()
    for record in records:
        abbr, target, source = record['state'], record['target'], record['source']
        office, district = target['office_type'], target.get('district')
        loaded = [r for r in baseline_states[abbr]['races'] if record['reason']=='mapped_identity' and r['election_type']=='GENERAL'
                  and r['type']==office and str(r['district'] or '')==str(district or '')]
        if office in ('BALLOT_MEASURE', 'OTHER_STATEWIDE'):
            loaded = [r for r in loaded if name_key(r['title'])==name_key(source['election_name'])]
        matches = loaded if len(loaded)==1 else []
        race = matches[0] if matches else None
        if race:
            matched_db.add(race['id'])
        source_names = {c['name'] for c in source.get('candidates', [])}
        mapped_names = {c['name'] for c in candidates[race['id']]} if race else set()
        missing = sorted(source_names-mapped_names)
        detail = details.get(source['id'], {})
        capable = bool(race and any(office in offices for offices in baseline_states[abbr]['general_routes'].values()))
        matrix.append(dict(state=abbr, source_id=source['id'], source_url=f"https://civicapi.org/api/v2/race/{source['id']}",
            source_office=source['type'], source_scope=source['election_type'], source_title=source['election_name'],
            source_district=source.get('district'), identity_status=record['reason'], target_office=office,
            target_district=district, exact_db_race_id=race['id'] if race else '', db_match_count=len(loaded),
            source_candidate_count=len(source_names), source_candidates_without_exact_db_name=' | '.join(missing),
            source_candidate_names_with_encoding_damage=' | '.join(sorted(n for n in source_names if '\ufffd' in n)),
            existing_office_route_potential=capable, civic_general_feed_connected=False,
            detail_identity_verified=detail.get('verified', False), detail_check_attempted=bool(detail),
            detail_regions=detail.get('regions', ''), detail_error=detail.get('error', ''),
            checked_utc=detail.get('checked_utc', '')))
        source_counts[abbr] += 1
    write_csv('source_contest_matrix.csv', matrix)
    unmatched = []
    for state in baseline['jurisdictions']:
        for race in state['races']:
            if race['election_type']=='GENERAL' and race['id'] not in matched_db:
                unmatched.append(dict(state=state['abbr'], race_id=race['id'], office=race['type'],
                    district=race['district'], title=race['title'], active_candidates=race['active_candidates'],
                    status='No unique strict source identity match; requires reconciliation, not proof of source absence'))
    write_csv('db_contests_requiring_reconciliation.csv', unmatched)
    state_rows=[]
    for abbr in sorted(states):
        state=baseline_states[abbr]
        src=[r for r in matrix if r['state']==abbr]
        counts=Counter(r['target_office'] for r in src)
        state_rows.append(dict(state=abbr, state_name=state['name'], loaded_general=state['general_race_count'],
            potential_routes=state['potentially_routable_loaded_races'], missing_candidate_rosters=len(state['general_races_without_candidates']),
            discovered_source_records=len(src), mapped_source_identities=sum(r['identity_status']=='mapped_identity' for r in src),
            source_review_required=sum(r['identity_status']!='mapped_identity' for r in src), source_details_verified=sum(r['detail_identity_verified'] for r in src),
            source_details_pending_or_failed=sum(not r['detail_identity_verified'] for r in src),
            federal=counts['SENATE']+counts['HOUSE']+counts['HOUSE_SPECIAL'], governor_or_dc_mayor=counts['GOVERNOR'],
            legislative=sum(r['identity_status']=='mapped_identity' and r['target_office'] in ('STATE_HOUSE','STATE_LEG_LOWER','STATE_LEG_UPPER') for r in src),
            other_named_statewide=sum(counts[k] for k in ('ATTORNEY_GENERAL','SECRETARY_OF_STATE','LIEUTENANT_GOVERNOR','OTHER_STATEWIDE')),
            measures=counts['BALLOT_MEASURE'], official_discovery_url=state['discovery_url']))
    write_csv('state_coverage_matrix.csv',state_rows)
    review=[r for r in matrix if r['identity_status']!='mapped_identity']
    write_csv('source_identity_review.csv',review)
    files=list((OUT / 'source_details').glob('*.json'))
    nonzero, premature_winners, region_types, manifest, geography = [], [], Counter(), [], []
    for path in files:
        raw=path.read_bytes(); payload=json.loads(raw)
        if any((c.get('votes') or 0)>0 for c in payload.get('candidates', [])):
            nonzero.append(int(path.stem))
        if any(c.get('winner') for c in payload.get('candidates', [])):
            premature_winners.append(int(path.stem))
        regions = list((payload.get('region_results') or {}).values())
        types = Counter(r.get('type', 'unknown') for r in regions)
        region_types.update(types)
        state_fips = states.get(payload.get('province'), {}).get('fips')
        invalid_counties = [str(r.get('name', '')) + ':' + str(r.get('fips')) for r in regions
            if r.get('type') == 'County' and (not isinstance(r.get('fips'), str)
            or len(r['fips']) != 5 or not r['fips'].isdigit() or not r['fips'].startswith(state_fips or 'INVALID'))]
        geography.append(dict(source_id=int(path.stem), state=payload.get('province'),
            regions=len(regions), region_types=json.dumps(dict(types),sort_keys=True),
            county_fips_requiring_review=' | '.join(invalid_counties),
            mixed_county_and_town_levels=bool(types['County'] and (types['Town'] or types['Township'])),
            note='Source shape only; geometry crosswalk, local completeness and reconciliation are not certified'))
        manifest.append(dict(file=path.name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw)))
    write_csv('local_geography_checks.csv', geography)
    (OUT/'detail_archive_manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    summary=dict(generated_utc=datetime.now(timezone.utc).isoformat(), jurisdictions=len(states),
        loaded_general=sum(s['general_race_count'] for s in baseline['jurisdictions']),
        potentially_routable=sum(s['potentially_routable_loaded_races'] for s in baseline['jurisdictions']),
        missing_candidate_rosters=sum(len(s['general_races_without_candidates']) for s in baseline['jurisdictions']),
        source_records=len(records), mapped_source_identities=sum(r['reason']=='mapped_identity' for r in records),
        source_review_required=len(review), source_office_counts=dict(Counter(r['target']['office_type'] for r in records)),
        metadata_details_checked=len(details), metadata_details_verified=sum(r['verified'] for r in details.values()),
        details_pending_or_failed=len(records)-sum(r['detail_identity_verified'] for r in matrix),
        exact_db_identity_matches=len(matched_db), db_identity_reconciliation=len(unmatched),
        matched_rosters_with_unmatched_source_names=sum(bool(r['exact_db_race_id'] and r['source_candidates_without_exact_db_name']) for r in matrix),
        archived_details=len(files), archived_details_with_nonzero_votes=len(nonzero), nonzero_vote_source_ids=nonzero,
        archived_details_with_winner_flag=len(premature_winners), region_types=dict(region_types),
        details_with_county_fips_requiring_review=sum(bool(r['county_fips_requiring_review']) for r in geography),
        details_with_mixed_county_and_town_levels=sum(r['mixed_county_and_town_levels'] for r in geography),
        legislative_geometry_unresolved_by_state=dict(Counter(r['state'] for r in review if r['identity_status']=='legislative_district_unresolved')),
        legislative_seat_or_term_unresolved_by_state=dict(Counter(r['state'] for r in review if r['identity_status']=='seat_position_or_term_unresolved')),
        statewide_types_requiring_review=dict(Counter(r['source_office'] for r in review if r['identity_status']=='outside_requested_scope')))
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary,indent=2))


if __name__=='__main__':
    main()
