"""Idempotent general-only roster/source bindings. Never imports or invents votes.

Preflight inputs are the archived, positively identified production sources in
output/audits/us_readiness_2026-11-03. Run on a database copy first. Incomplete
identities are written to the review ledger, never silently promoted to ready.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import json
import hashlib
from pathlib import Path
import re

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Office, OfficeType, Race, ElectionType, RaceStatus, Candidate, County, AlaskaHouseDistrict, EnhancedVotingElection
from app.services.us_general_results import CONFIG, DATE, unit_key, name_key, validate_identity
from scripts.us_general_identity import legislative_lookup

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / 'output/audits/us_readiness_2026-11-03'


def source_detail(audit, source_id, updates=None):
    """Prefer a versioned current detail only after its production revalidation."""
    audit=Path(audit)
    manifest=audit/'current_roster_details.json'
    if updates is None:
        updates=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    entry=updates.get(str(source_id))
    relative=entry['file'] if entry else f'source_details/{source_id}.json'
    path=(audit/relative).resolve()
    if not path.is_relative_to(audit.resolve()):
        raise ValueError('source archive path escaped audit directory')
    raw=path.read_bytes()
    if entry and hashlib.sha256(raw).hexdigest()!=entry['sha256']:
        raise ValueError('current detail archive checksum changed')
    return json.loads(raw.decode('utf-8')),relative


def prepare_schema(engine):
    Base.metadata.create_all(engine)
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            present = {c['name'] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name not in present and column.nullable:
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {column.type.compile(dialect=engine.dialect)}'))


MEASURE_YES = {'yes', 'for', 'approve', 'approved', 'retain'}
MEASURE_NO = {'no', 'against', 'reject', 'rejected'}


def party_code(value):
    value = str(value or '').strip()
    known = {'Democratic':'DEM','Democrat':'DEM','Republican':'REP','Independent':'IND','Nonpartisan':'NP',
        'Democratic-Farmer-Labor':'DEM','Democratic–Farmer–Labor':'DEM','Libertarian':'LIB','Green':'GRN',
        'Constitution':'CST','Working Families':'WFP','Independent American':'IAP','No Party Affiliation':'IND'}
    known.update({'D':'DEM','R':'REP','NPA':'IND','UNA':'IND','GRE':'GRN','NON':'NP'})
    if value.startswith('(Prefers ') and value.endswith(' Party)'):
        value=value[len('(Prefers '):-len(' Party)')]
    aliases={key.casefold():code for key,code in known.items()}
    aliases.update({'dem':'DEM','rep':'REP','ind':'IND','lib':'LIB','grn':'GRN','np':'NP'})
    aliases.update({'dem/non':'DEM','rep/non':'REP'})  # joint-ticket affiliations: governor's own party first
    return aliases.get(value.casefold(),value or 'OTHER')


def name_forms(name):
    """Literal given/family names and explicitly quoted nicknames; no edit-distance matching."""
    forms={name_key(name)}
    clean=re.sub(r'\s+(?:Jr\.?|Sr\.?|II|III|IV)$','',name,flags=re.I)
    nick=re.search(r'"([^"\n]+)"',clean)
    tokens=re.sub(r'"[^"\n]+"','',clean).split()
    if len(tokens)>=2:
        forms.add(name_key(tokens[0]+' '+tokens[-1]))
        if nick:
            forms.add(name_key(nick[1]+' '+tokens[-1]))
    return forms


def official_rosters(db, registry, audit):
    from app.services import enhanced_voting_client as ev,ncsbe_client as nc
    from scripts.probe_us_general_feeds import EV_SITES
    checks=json.loads((audit/'official_feed_preflight.json').read_text())
    registry['official_contests']={}
    registry['official_rosters']={}
    parsed=nc.parse_precinct_zip((audit/'NC_precinct_results.zip').read_bytes())
    for state in checks:
        abbr=state['state']
        fips=next((b['fips'] for b in registry['races'].values() if b['state']==abbr),None)
        if not fips:
            continue
        items=[]
        if abbr!='NC':
            metadata=json.loads((audit/f'{abbr}_metadata.json').read_text(encoding='utf-8'))
            if metadata.get('isProduction') is not True or metadata.get('electionDate')!=DATE:
                continue
            raw=json.loads((audit/f'{abbr}_items.json').read_text(encoding='utf-8'))
            items=raw['data'] if isinstance(raw,dict) else raw
            base,slug=EV_SITES[abbr]
            base=f'{base}/elections/{slug}'
            config=db.query(EnhancedVotingElection).filter_by(state_fips=fips,base_url=base,election_id=state['election_id']).first()
            if config is None:
                db.add(EnhancedVotingElection(state_fips=fips,base_url=base,election_id=state['election_id'],party=None,
                    last_verified=date.fromisoformat(DATE),source_url=base+'/'+state['election_id']))
            if abbr=='GA':
                # The official production feed has statewide measures absent from
                # the secondary feed. Their published identifiers are sufficient
                # to create shells without guessing a legacy placeholder's purpose.
                for item in items:
                    name=ev._english_text(item.get('name'))
                    match=re.fullmatch(r'Proposed Constitutional (Amendment \d+)',name)
                    if not match:continue
                    office=db.query(Office).filter_by(state_fips=fips,type=OfficeType.BALLOT_MEASURE,district=match[1]).first()
                    if office is None:
                        office=Office(state_fips=fips,type=OfficeType.BALLOT_MEASURE,district=match[1],title=name)
                        db.add(office);db.flush()
                    race=db.query(Race).filter_by(office_id=office.id,election_type=ElectionType.GENERAL,election_date=date.fromisoformat(DATE)).first()
                    if race is None:
                        db.add(Race(office_id=office.id,election_type=ElectionType.GENERAL,election_date=date.fromisoformat(DATE),status=RaceStatus.UPCOMING))
                db.flush()
        for race in db.query(Race).join(Office).filter(Race.election_type==ElectionType.GENERAL,Race.election_date==date.fromisoformat(DATE),Office.state_fips==fips).all():
            office=race.office
            choices=[]
            if abbr=='NC':
                contest=parsed.contests.get(nc.contest_name_for(office.type,office.district))
                if contest is None or contest.vote_for!=1:
                    continue
                choices=[(nc.MEASURE_CHOICES.get(name,name) if office.type==OfficeType.BALLOT_MEASURE else name,party_code(party)) for name,party in contest.choices]
            else:
                available=items
                if office.seat_position:
                    available=[i for i in items if re.search(r'\b(?:pos(?:ition)?\.?)\s*'+re.escape(office.seat_position)+r'\b',ev._english_text(i.get('name')),re.I)]
                if office.term_label:
                    want='unexpired' in office.term_label.lower()
                    available=[i for i in available if ('unexpired' in ev._english_text(i.get('name')).lower())==want]
                contest=ev.match_contest(available,office.type,office.district)
                if contest is None:
                    continue
                for choice in contest.get('summaryResults',{}).get('ballotOptions',[]):
                    party=choice.get('party') or {}
                    choices.append((ev._english_text(choice.get('name')),party_code(ev._english_text(party.get('name')) or party.get('abbreviation'))))
                registry['official_contests'][str(race.id)]=dict(base_url=base,election_id=state['election_id'],contest_id=str(contest['id']))
            if office.type==OfficeType.BALLOT_MEASURE:
                # A measure's choices carry no party in the source; the map colours them by the YES / NO family, so a Yes/For/Approve choice is YES and a No/Against/Reject choice is NO (never "OTHER", which draws grey).
                choices=[(name,'YES' if name.strip().casefold() in MEASURE_YES else 'NO' if name.strip().casefold() in MEASURE_NO else party) for name,party in choices]
            if not choices or len({name for name,party in choices})!=len(choices):
                continue
            registry['official_rosters'][str(race.id)]={'provider':'NcsbeResultsProvider' if abbr=='NC' else 'EnhancedVotingResultsProvider','election_date':DATE,'fips':fips,'state':abbr,'office_id':office.id,'office_type':office.type.value}
            existing=list(race.candidates)
            chosen,aliases=set(),{}
            for name,party in choices:
                display_name=ev.clean_georgia_candidate_name(name) if abbr=='GA' else name
                direct=[c for c in existing if name_key(c.name)==name_key(display_name)]
                active=[c for c in direct if not c.withdrawn]
                if len(active)==1:
                    direct=active
                elif len(direct)>1:
                    direct=[c for c in direct if party_code(c.party)==party]
                if not direct:
                    direct=[c for c in existing if party_code(c.party)==party and name_forms(c.name)&name_forms(display_name)]
                    active=[c for c in direct if not c.withdrawn]
                    if len(active)==1:direct=active
                candidate=direct[0] if len(direct)==1 else None
                if candidate is None:
                    candidate=Candidate(race_id=race.id,name=display_name,party=party,incumbent=False,withdrawn=False)
                    db.add(candidate);db.flush();registry['counts']['official_candidates_added']=registry['counts'].get('official_candidates_added',0)+1
                if candidate.id in chosen:
                    raise ValueError(f'ambiguous official aliases in race {race.id}')
                candidate.withdrawn=False
                chosen.add(candidate.id);aliases[name]=candidate.id
            for candidate in existing:
                if candidate.id not in chosen:
                    candidate.withdrawn=True  # dated official ballot roster supersedes derived nominees, preserving history/photos
            registry['official_aliases'][str(race.id)]=aliases
            binding=registry['races'].get(str(race.id))
            if binding and {c['candidate_id'] for c in binding['choices'].values()}!=chosen:
                binding['disabled_reason']='authoritative_roster_differs_from_secondary_source'
            registry['counts']['official_rosters_verified']=registry['counts'].get('official_rosters_verified',0)+1


def geometry_registry(db):
    by_state = defaultdict(list)
    for county in db.query(County).all():
        by_state[county.state_fips].append((county.fips,county.name))
    by_state['02'] = [(r.district_number,r.name) for r in db.query(AlaskaHouseDistrict).all()]
    out = {}
    towns = {'09','23','25','33','44','50'}
    for fips, rows in by_state.items():
        names, collisions = {}, set()
        for code, name in rows:
            key = unit_key(name)
            if key in names and names[key]!=code:
                collisions.add(key)
            names[key] = code
        allowed = ['Town','Township','City'] if fips in towns else ['County','Parish']
        if fips == '51':
            allowed.append('City')
        if fips == '02':
            allowed = ['House District']
        if fips == '11':
            allowed = ['Ward']
        if fips=='02':
            names.update({str(int(code)):code for code,_ in rows})
        out[fips] = dict(allowed_types=allowed,by_id={str(k):str(k) for k,_ in rows},by_full_name={name_key(n):k for k,n in rows},
                        by_name={k:v for k,v in names.items() if k not in collisions})
    return out


def target_for(record):
    target = dict(record['target'])
    source = record['source']
    if record['state']=='NH' and record['reason']=='legislative_district_unresolved':
        data=json.loads((ROOT/'app/static/data/legislative/33_lower_seats.json').read_text())
        match=re.fullmatch(r'New Hampshire State House (.+) County District (\d+)',source['election_name'])
        if match and match[1] in data['county_codes']:
            code=data['county_codes'][match[1]]+str(int(match[2]))
            if code in data['floterial_codes']:
                return dict(office_type='STATE_LEG_LOWER',district=code,seats=data['districts'][code],floterial=True)
    if record['reason'] == 'legislative_district_unresolved' and record['state']=='ID':
        match = re.fullmatch(r'ID-HD-0*(\d+)([AB])',source.get('district') or '')
        if match and match[1].zfill(3) in set(legislative_lookup('16','lower').values()):
            return dict(office_type='STATE_LEG_LOWER',district=match[1].zfill(3),seat_position=match[2])
    if record['reason'] == 'seat_position_or_term_unresolved':
        if record['state']=='WA':
            match = re.search(r'\bPosition ([12])$',source['election_name'])
            if match:
                target['seat_position'] = match[1]
                return target
        if record['state']=='WV':
            target['term_label'] = 'Unexpired Term' if 'Unexpired Term' in source['election_name'] else 'Regular Term'
            return target
    if record['reason']=='mapped_identity':
        return target
    # Explicit same-state executive labels with inconsistent source categories.
    if source['election_type']=='Statewide':
        titles = {'Education':'OTHER_STATEWIDE','Tax Commissioner':'OTHER_STATEWIDE',
                  'Public Service Commission 3':'OTHER_STATEWIDE','Public Service Commission 5':'OTHER_STATEWIDE'}
        titles.update({name:'OTHER_STATEWIDE' for name in ('Judicial','Supreme Court','Judiciary','State Supreme Court',
            'Trustee','University Board','Court of Criminal Appeals','Shadow Representative','Shadow Senator',
            'State Board of Education','Judge of the Court of Appeals')})
        office = titles.get(source['type'])
        if record['state']=='SC' and source['type']=='Statewide':
            suffix = source['election_name'].removeprefix('South Carolina ')
            office = {'Attorney General':'ATTORNEY_GENERAL','Secretary of State':'SECRETARY_OF_STATE',
                      'Agriculture Commissioner':'OTHER_STATEWIDE','Comptroller General':'OTHER_STATEWIDE',
                      'Superintendent of Education':'OTHER_STATEWIDE','Treasurer':'OTHER_STATEWIDE'}.get(suffix)
        if office:
            return dict(office_type=office,district=None,title=source['election_name'])
    return None


def district_key(value):
    value = str(value or '')
    return str(int(value)) if value.isdigit() else value


def import_registry(db, audit=AUDIT, previous=None):
    from app.services.us_general_results import resolve_unit
    audit = Path(audit)
    manifest=audit/'current_roster_details.json'
    detail_updates=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    title_aliases=json.loads((ROOT/'ingestion/us_general_title_aliases.json').read_text(encoding='utf-8'))
    inventory = json.loads((audit/'classified_inventory.json').read_text(encoding='utf-8'))['records']
    details_ok = {r['source_id'] for r in json.loads((audit/'detail_preflight.json').read_text()) if r['verified']}
    registry = dict(schema_version=1,election_date=DATE,generated_utc=datetime.now(timezone.utc).isoformat(),
                    source='https://civicapi.org',attribution='civicAPI',races={},official_aliases={},geographies=geometry_registry(db))
    offices = db.query(Office).all()
    races = db.query(Race).filter(Race.election_type==ElectionType.GENERAL,Race.election_date==date.fromisoformat(DATE)).all()
    by_office = defaultdict(list)
    for race in races:
        by_office[race.office_id].append(race)
    counts, review = Counter(), []
    source_identities=Counter((r['state'],r['source']['type'],r['source']['election_type'],r['source']['election_name']) for r in inventory)
    for record in inventory:
        source, state, fips = record['source'], record['state'], record['fips']
        if source_identities[(state,source['type'],source['election_type'],source['election_name'])]>1:
            review.append(dict(state=state,source_id=source['id'],name=source['election_name'],reason='duplicate_source_contest_identity'))
            continue
        target = target_for(record)
        if not target or source['id'] not in details_ok:
            review.append(dict(state=state,source_id=source['id'],name=source['election_name'],reason=record['reason']))
            continue
        detail,detail_archive=source_detail(audit,source['id'],detail_updates)
        if any('\ufffd' in c['name'] for c in detail.get('candidates',[])):
            review.append(dict(state=state,source_id=source['id'],name=source['election_name'],reason='encoding_damaged_candidate_name'))
            continue
        kind = OfficeType(target['office_type'])
        district = target.get('district')
        position, term = target.get('seat_position'),target.get('term_label')
        matches = [o for o in offices if o.state_fips==fips and o.type==kind
                   and district_key(o.district)==district_key(district) and o.seat_position==position
                   and (o.term_label==term or (term=='Regular Term' and o.term_label is None))]
        if state=='DC' and source['type']=='Delegate':
            matches=[o for o in offices if o.state_fips==fips and o.type==OfficeType.HOUSE]
        if kind in (OfficeType.BALLOT_MEASURE,OfficeType.OTHER_STATEWIDE):
            # Measures already store Question/Amendment identifiers in district.
            matches = [o for o in offices if o.state_fips==fips and o.type==kind and
                       name_key(o.title or '')==name_key(source['election_name'])]
            if kind==OfficeType.BALLOT_MEASURE and not matches:
                matches = [o for o in offices if o.state_fips==fips and o.type==kind and len(name_key(o.title or ''))>=20
                           and name_key(o.title) in name_key(source['election_name'])]
            if kind==OfficeType.BALLOT_MEASURE and not matches:
                label = re.sub(r'^'+re.escape(record.get('state',''))+r'\s+','',source['election_name'])
                # Only unambiguous explicit identifiers, never number-only across different kinds.
                for o in offices:
                    if o.state_fips==fips and o.type==kind and o.district and re.search(r'\b'+re.escape(o.district)+r'\b',source['election_name'],re.I):
                        matches.append(o)
        if len(matches)>1:
            review.append(dict(state=state,source_id=source['id'],name=source['election_name'],reason='ambiguous_existing_office'))
            continue
        office = matches[0] if matches else None
        if office is not None and term=='Regular Term' and office.term_label is None:
            office.term_label=term
        if office is None:
            if kind==OfficeType.BALLOT_MEASURE:
                label = re.search(r'\b(?:State Question|Question|Amendment|Proposition|Measure|Initiative|Referendum)\s+(?:No\.?\s*)?[A-Z0-9]+\b',source['election_name'])
                district = label[0] if label else source['election_name']
            if kind==OfficeType.STATE_HOUSE and district and district.isdigit():
                district=district.zfill(2)
            office=Office(state_fips=fips,type=kind,district=district,seat_position=position,term_label=term,
                          title=source['election_name'] if kind in (OfficeType.BALLOT_MEASURE,OfficeType.OTHER_STATEWIDE) or position or term or target.get('floterial') else None)
            db.add(office);db.flush();offices.append(office);counts['offices_added']+=1
        if state=='NH' and kind==OfficeType.STATE_LEG_LOWER:
            official_seats=json.loads((ROOT/'app/static/data/legislative/33_lower_seats.json').read_text())
            office.seats=official_seats['districts'][office.district]
        if state=='VT' and kind in (OfficeType.STATE_LEG_LOWER,OfficeType.STATE_LEG_UPPER):
            chamber='lower' if kind==OfficeType.STATE_LEG_LOWER else 'upper'
            official_seats=json.loads((ROOT/f'app/static/data/legislative/50_{chamber}_seats.json').read_text())
            office.seats=official_seats['districts'][office.district]
        existing = by_office[office.id]
        if len(existing)>1:
            review.append(dict(state=state,source_id=source['id'],name=source['election_name'],reason='ambiguous_existing_general_race'))
            continue
        race=existing[0] if existing else Race(office_id=office.id,election_type=ElectionType.GENERAL,election_date=date.fromisoformat(DATE),status=RaceStatus.UPCOMING,party=None,is_runoff=False,is_special=False)
        if not existing:
            db.add(race);db.flush();by_office[office.id].append(race);counts['races_added']+=1
        binding=dict(source_id=source['id'],state=state,fips=fips,office_id=office.id,office_type=kind.value,district=office.district,
                     source_type=source['type'],source_scope=source['election_type'],source_name=source['election_name'],test_data=False,
                     verified_utc=registry['generated_utc'],choices={},units={})
        binding['detail_archive']=detail_archive
        alias=title_aliases.get(str(source['id']))
        if alias and alias['state']==state and alias['archived_name']==binding['source_name']:
            binding['source_name_aliases']=[alias['current_name']]
        validate_identity(detail,binding)
        existing_candidates=db.query(Candidate).filter(Candidate.race_id==race.id).all()
        prior=(previous or {}).get('races',{}).get(str(race.id),{})
        if prior.get('source_id')!=binding['source_id'] or prior.get('office_id')!=office.id:
            prior={}
        used=set()
        for c in detail['candidates']:
            cparty=c['name'].upper() if c['name'] in ('Yes','No') else party_code(c.get('party'))
            found=[old for old in existing_candidates if name_key(old.name)==name_key(c['name'])
                   and (kind==OfficeType.BALLOT_MEASURE or party_code(old.party)==cparty)]
            if not found and kind!=OfficeType.BALLOT_MEASURE:
                peers=[other for other in detail['candidates'] if other.get('party')==c.get('party') and name_forms(other['name'])&name_forms(c['name'])]
                if len(peers)==1:
                    found=[old for old in existing_candidates if party_code(old.party)==party_code(c.get('party')) and name_forms(old.name)&name_forms(c['name'])]
            # Retain the reviewed person ID when the SAME source choice ID and
            # literal name remain but its party/ticket label changes. Preserve
            # the existing map color and flag the affiliation for review.
            if not found:
                retained=prior.get('choices',{}).get(str(c['candidate_id']))
                if retained and name_key(retained['source_name'])==name_key(c['name']):
                    found=[old for old in existing_candidates if old.id==retained['candidate_id']
                           and old.name==retained['db_name']]
                    if found:
                        binding.setdefault('source_party_review',[]).append(dict(candidate_id=found[0].id,
                            db_party=found[0].party,current_source_party=c.get('party')))
            if len(found)>1:
                active=[old for old in found if not old.withdrawn]
                if len(active)==1:
                    found=active
                else:
                    raise ValueError(f'ambiguous candidate identity in race {race.id}')
            candidate=found[0] if found else Candidate(race_id=race.id,name=c['name'],party=cparty,incumbent=bool(c.get('incumbent')),withdrawn=False)
            if not found:
                db.add(candidate);db.flush();counts['candidates_added']+=1
            if candidate.id in used:
                raise ValueError('two source choices mapped to one candidate')
            used.add(candidate.id)
            binding['choices'][str(c['candidate_id'])]=dict(candidate_id=candidate.id,db_name=candidate.name,source_name=c['name'],source_party=c.get('party'))
        binding['unmatched_db_candidates']=[c.id for c in existing_candidates if not c.withdrawn and c.id not in used]
        if binding['unmatched_db_candidates']:
            counts['rosters_with_existing_candidates_requiring_review']+=1
        direct_units={resolve_unit(region,registry['geographies'].get(fips,{})) for region in (detail.get('region_results') or {}).values()}
        for code,region in (detail.get('region_results') or {}).items():
            db_id=resolve_unit(region,registry['geographies'].get(fips,{}))
            rollup=False
            if db_id is None and fips=='33' and region.get('type') in ('Town','Ward'):
                ward=re.fullmatch(r'(.+) Ward (\d+)',region.get('name',''),re.I)
                if ward:
                    parent=registry['geographies'][fips]['by_name'].get(unit_key(ward[1]))
                    if parent and parent not in direct_units:
                        db_id,rollup=parent,True  # sum real constituent wards; never allocate a county's votes
            if db_id is not None:
                binding['units'][str(code)]=dict(db_id=db_id,source_name=region['name'],source_type=region['type'])
                if rollup:
                    binding['units'][str(code)]['rollup_group']=db_id
        if str(race.id) in registry['races']:
            raise ValueError(f'two source contests mapped to race {race.id}')
        registry['races'][str(race.id)]=binding
        counts['bound_races']+=1
        counts['bound_local_units']+=len(binding['units'])
    # Exact source names/case/punctuation only. Unreviewed nickname/middle-name
    # changes fall back to the pinned source instead of fuzzy candidate merges.
    official=json.loads((audit/'candidate_mapping_check.json').read_text())
    db_candidates={r.id:list(r.candidates) for r in db.query(Race).filter(Race.id.in_([int(k) for k in registry['races']])).all()}
    for record in official:
        names=record.get('source_not_in_db',[])
        aliases={}
        for name in names:
            matches=[c for c in db_candidates.get(record['race_id'],[]) if name_key(c.name)==name_key(name)]
            if len(matches)==1:
                aliases[name]=matches[0].id
        if aliases:
            registry['official_aliases'][str(record['race_id'])]=aliases
    registry['counts']=dict(counts)
    official_rosters(db,registry,audit)
    for rid,binding in registry['races'].items():
        if rid in registry['official_rosters']:
            binding['unmatched_db_candidates']=[]
    registry['counts']['rosters_with_existing_candidates_requiring_review']=sum(bool(b.get('unmatched_db_candidates')) and not b.get('disabled_reason') for b in registry['races'].values())
    registry['review_required']=review
    return registry


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,required=True)
    parser.add_argument('--registry',type=Path,required=True)
    parser.add_argument('--apply',action='store_true',help='Required; use a database copy first')
    args=parser.parse_args()
    if not args.apply:
        parser.error('Use --apply with a disposable database copy for the preflight')
    engine=create_engine('sqlite:///'+args.database.resolve().as_posix())
    prepare_schema(engine)
    with sessionmaker(bind=engine)() as db:
        try:
            previous=json.loads(args.registry.read_text(encoding='utf-8')) if args.registry.exists() else None
            registry=import_registry(db,previous=previous)
            db.commit()
        except BaseException:
            db.rollback();raise
    args.registry.parent.mkdir(parents=True,exist_ok=True)
    temp=args.registry.with_suffix('.tmp')
    temp.write_text(json.dumps(registry,indent=2,ensure_ascii=False),encoding='utf-8')
    temp.replace(args.registry)
    print(json.dumps({'counts':registry['counts'],'review_required':len(registry['review_required'])},indent=2))


if __name__=='__main__':
    main()
