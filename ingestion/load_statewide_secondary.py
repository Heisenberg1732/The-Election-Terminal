"""Build reviewed general-election fallback bindings from archived public feeds.

Run on a disposable SQLite copy first. Imports rosters/bindings only, no votes.
Legislative contests are deliberately outside this command's scope.
"""
import argparse
from collections import defaultdict,Counter
from datetime import date,datetime,timezone
import json
from pathlib import Path
import re

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker,joinedload

from app.models.election import Race,OfficeType,ElectionType,Candidate
from app.services import statewide_secondary as secondary
from app.services.us_general_results import read_registry,name_key,unit_key
from ingestion.load_us_general_results import party_code,name_forms

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE=ROOT/'output/audits/statewide_priority_2026-11-03'
OFFICES={'S':OfficeType.SENATE,'H':OfficeType.HOUSE,'G':OfficeType.GOVERNOR,
 'A':OfficeType.ATTORNEY_GENERAL,'K':OfficeType.SECRETARY_OF_STATE,'SS':OfficeType.SECRETARY_OF_STATE,'L':OfficeType.LIEUTENANT_GOVERNOR,
 'M':OfficeType.GOVERNOR,'RR':OfficeType.OTHER_STATEWIDE}


def party(value):
    return party_code({'gop':'REP','dem':'DEM','ind':'IND','yes':'YES','no':'NO','lib':'LIB','grn':'GRN','np':'NP'}.get(str(value).lower(),value))


def number(text):
    m=re.search(r'\b(?:amendment|question|measure|issue|proposition|proposal)\s*(?:no\.?\s*)?([0-9]+|[A-Z])\b',text or '',re.I)
    return m[1].upper() if m else None


def ballot_name(text):
    prior=None
    while prior!=text:
        prior=text
        text=re.sub(r'\s*\((?:I|DEM|REP|D|R|Democrat|Democratic|Republican|Rep|Dem|Ind|Independent|Lib|Libertarian)\)\s*$','',text,flags=re.I)
    return re.sub(r'\(([^()]+)\)',r'"\1"',text.strip())


def build(db):
    primary=read_registry()
    races=db.query(Race).options(joinedload(Race.office),joinedload(Race.candidates)).filter(
        Race.election_type==ElectionType.GENERAL,Race.election_date==date(2026,11,3)).all()
    races=[r for r in races if r.office.type not in {OfficeType.STATE_LEG_UPPER,OfficeType.STATE_LEG_LOWER,OfficeType.STATE_HOUSE}]
    byid={str(r.id):r for r in races};state={b['state']:b['fips'] for b in primary['races'].values()}
    config=dict(election_date=secondary.DATE,generated_utc=datetime.now(timezone.utc).isoformat(),races={},aliases={},joint_tickets={})
    counts=Counter();issues=[]
    # Explicitly reconciled purpose-to-number records. Preserve historical IDs;
    # the existing numbered, source-bound race is the displayed canonical record.
    # Reviewed published titles, not fuzzy matches. Bill/initiative placeholders
    # are retained unless the numbered production question has the same purpose.
    for old,new in [(1688,6441),(1744,8657),(1695,7482),(1730,8072),
        (1633,5650),(1635,5651),
        (1641,5819),(1642,5825),(1646,5821),(1648,5820),
        (1680,6397),
        (1682,6547),(1683,6548),(1684,6549),(1685,6546),
        (1741,8005),(1742,8003),(1743,8004),
        (1751,9089),(1752,9090),(1753,9091),(1754,9093),(1755,9092)]:
        if str(old) in byid and str(new) in byid and byid[str(old)].office.state_fips==byid[str(new)].office.state_fips:
            config['aliases'][str(old)]=new
    # GA's official production feed supplies all three published numbered measures.
    ga={r.office.district:r.id for r in races if r.office.state_fips=='13' and r.office.type==OfficeType.BALLOT_MEASURE
        and r.office.district in ('Amendment 1','Amendment 2','Amendment 3')}
    for old,label in [(1677,'Amendment 1'),(1679,'Amendment 2'),(1678,'Amendment 3')]:
        if label in ga:config['aliases'][str(old)]=ga[label]
    def identifier(text):
        match=re.search(r'\b(amendment|question|measure|issue|proposition|proposal)\s+([0-9]+|[A-Z])\b',text or '',re.I)
        return (match[1].lower(),match[2].upper()) if match else None
    for old in races:
        if old.office.type!=OfficeType.BALLOT_MEASURE or str(old.id) in primary['races']:continue
        key=identifier(old.office.district)
        if key is None:continue
        matches=[r for r in races if r.office.type==OfficeType.BALLOT_MEASURE and r.office.state_fips==old.office.state_fips
                 and str(r.id) in primary['races'] and identifier(r.office.district)==key]
        if len(matches)==1 and matches[0].id!=old.id:config['aliases'][str(old.id)]=matches[0].id

    def find_measure(abbr,n):
        if not n:return None
        candidates=[r for r in races if r.office.state_fips==state[abbr] and r.office.type==OfficeType.BALLOT_MEASURE
                    and str(r.id) not in config['aliases'] and number(r.office.district or '')==n]
        pinned=[r for r in candidates if str(r.id) in primary['races'] or str(r.id) in primary.get('official_rosters',{})]
        if len(pinned)==1:return pinned[0]
        return candidates[0] if len(candidates)==1 else None

    def bind(race,vendor,row,local,url,archive):
        if race is None:return
        rid=str(race.id)
        binding=dict(vendor=vendor,url=url,archive=archive,source_id=secondary.source_key(row) if vendor=='nbc' else row['raceName'] if vendor=='fox' else str(row['id']),
            source_name=(row.get('officeName') or row.get('name') or row.get('raceName')) if vendor=='nbc' else row['raceName'] if vendor=='fox' else row.get('description') or row['officeName'],
            state=next(a for a,f in state.items() if f==race.office.state_fips),fips=race.office.state_fips,
            office_type=race.office.type.value,choices={},units={})
        existing=db.query(Candidate).filter_by(race_id=race.id).all()
        for code,name,affiliation,votes in secondary.choices(row,vendor):
            matches=[c for c in existing if name_key(c.name)==name_key(name) and (race.office.type==OfficeType.BALLOT_MEASURE or party(c.party)==party(affiliation))]
            active=[c for c in matches if not c.withdrawn]
            if len(active)==1:matches=active
            if not matches or not any(not c.withdrawn for c in matches):
                variants=[c for c in existing if not c.withdrawn and party(c.party)==party(affiliation) and name_forms(ballot_name(c.name))&name_forms(name)]
                aliases=primary.get('official_aliases',{}).get(rid,{})
                for alias,cid in aliases.items():
                    candidate=next((c for c in existing if c.id==cid and not c.withdrawn),None)
                    if candidate and party(candidate.party)==party(affiliation) and name_forms(ballot_name(alias))&name_forms(name) and candidate not in variants:
                        variants.append(candidate)
                active=[c for c in variants if not c.withdrawn]
                if active:matches=active
            if len(matches)>1:
                pinned={c['candidate_id'] for c in primary['races'].get(rid,{}).get('choices',{}).values()}
                preferred=[c for c in matches if c.id in pinned and not c.withdrawn]
                if len(preferred)==1:matches=preferred
            if race.id==1892 and name=='Jack Reed':
                matches=[c for c in existing if c.id==24098]  # incumbent John F. (Jack) Reed; official roster identity
            if race.id==630 and name=='Gabe Amo':matches=[c for c in existing if c.id==24091]
            if race.id==410 and name=='Morgan Griffith':matches=[c for c in existing if c.id==23672]
            # Reviewed full-name correction of the Independent governor on MA's
            # official James/Kittredge ticket; retain the original portrait/ID.
            if race.id==1959 and name=='Andrea James':
                matches=[c for c in existing if c.id==16022]
            if len(matches)>1:
                issues.append(dict(race_id=race.id,reason='ambiguous_secondary_candidate',name=name));return
            candidate=matches[0] if matches else None
            if candidate is None:
                candidate=Candidate(race_id=race.id,name=name,party=party(affiliation),withdrawn=False,incumbent=False)
                db.add(candidate);db.flush();existing.append(candidate);counts['candidates_added']+=1
            if candidate.withdrawn:
                issues.append(dict(race_id=race.id,reason='secondary_choice_withdrawn_in_official_roster',name=name));return
            binding['choices'][code]=dict(candidate_id=candidate.id,db_name=candidate.name,source_name=name,source_party=affiliation)
        if len({c['candidate_id'] for c in binding['choices'].values()})!=len(binding['choices']):
            issues.append(dict(race_id=race.id,reason='secondary_choice_identity_collision'));return
        geo=primary['geographies'].get(binding['fips'],{})
        for key,detail in local.items():
            native=geo.get('by_id',{}).get(str(key))
            if native is None:
                native=geo.get('by_name',{}).get(unit_key(detail.get('raceName',key)))
            if native:binding['units'][str(key)]=native
        previous=config['races'].setdefault(rid,[])
        if not any(b['vendor']==vendor and b['source_id']==binding['source_id'] for b in previous):
            previous.append(binding);counts[vendor+'_bindings']+=1
        return binding

    for file in sorted((EVIDENCE/'nbc_details').glob('*.json')):
        data=json.loads(file.read_text(encoding='utf-8'))
        if data.get('electionSeason')!='2026' or data.get('electionType')!='general' or data.get('stateAbbr') not in state:continue
        abbr=data['stateAbbr'];fips=state[abbr]
        for row,local,day in secondary.nbc_contests(data):
            if str(day)[:10]!='2026-11-03':continue
            if str(row.get('officeCode','')).startswith('I'):
                label=row.get('officeName','');n=number(label)
                if n is None:
                    m=re.match(r'(\d+|[A-Z])\s*[-:]',label);n=m[1] if m else None
                race=find_measure(abbr,n)
            else:
                kind=OFFICES.get(row.get('officeCode') or data.get('supportedOfficeCode'))
                if kind is None:continue
                district=str(int(row.get('district') or 0)) if kind==OfficeType.HOUSE else None
                candidates=[r for r in races if r.office.state_fips==fips and r.office.type==kind
                    and (kind!=OfficeType.HOUSE or str(int(r.office.district or 0))==district)]
                if kind==OfficeType.HOUSE and not candidates and district=='1':
                    # NBC labels a sole statewide congressional seat District 1;
                    # Census/app identities use 00 (and 98 for D.C.'s delegate).
                    at_large=[r for r in races if r.office.state_fips==fips and r.office.type==kind and r.office.district in ('0','00','98')]
                    if len(at_large)==1:candidates=at_large
                if kind==OfficeType.OTHER_STATEWIDE:
                    candidates=[r for r in candidates if name_key(row.get('officeName','')) in name_key(r.office.title or '')]
                race=candidates[0] if len(candidates)==1 else None
            bind(race,'nbc',row,local,data.get('updateUrl') or 'https://www.nbcnews.com/firecracker/api/v2/state-results/2026-elections/'+file.stem,str(file.relative_to(ROOT)))
    exact_npr={('NC','84445'):8005,('OH','84503'):8657,('VT','85083'):1765,('VT','85084'):1766,('TN','85025'):1761,('TN','85026'):1762}
    for file in sorted((EVIDENCE/'npr').glob('*.json')):
        data=json.loads(file.read_text(encoding='utf-8'));abbr=file.stem
        for row in data.get('results',[]):
            if row.get('test') is not False or row.get('type') not in ('General','Special General'):continue
            if row.get('office') in ('S','H','USD'):
                kind=OfficeType.SENATE if row['office']=='S' else OfficeType.HOUSE
                candidates=[r for r in races if r.office.state_fips==state[abbr] and r.office.type==kind]
                if kind==OfficeType.HOUSE and len(candidates)>1:
                    district=re.search(r'\d+',str(row.get('seat') or ''))
                    candidates=[r for r in candidates if district and int(r.office.district or 0)==int(district[0])]
                if len(candidates)==1 and str(candidates[0].id) not in config['races']:
                    b=bind(candidates[0],'npr',row,{},f'https://apps.npr.org/2026-election-results/data/states/{abbr}.json',str(file.relative_to(ROOT)))
                    if b:b['source_office']=row['office']
                continue
            if row.get('office')!='I':continue
            rid=exact_npr.get((abbr,str(row['id'])))
            n=number(row.get('description',''))
            if n is None:
                m=re.match(r'(\d+|[A-Z])\s*[-:]',row.get('seat',''));n=m[1] if m else None
            race=byid.get(str(rid)) if rid else find_measure(abbr,n)
            bind(race,'npr',row,{},f'https://apps.npr.org/2026-election-results/data/states/{abbr}.json',str(file.relative_to(ROOT)))
    for file in sorted((EVIDENCE/'fox').glob('*.json')):
        data=json.loads(file.read_text(encoding='utf-8'));abbr=file.stem
        for row in data.get('ballotMeasures',[]):
            match=re.match(r'(\d+|[A-Z])\s*[-:]',row.get('raceName',''))
            race=find_measure(abbr,match[1] if match else None)
            b=bind(race,'fox',row,{},'https://www.foxnews.com'+data['path'],str(file.relative_to(ROOT)))
            if b:b['page_path']=data['path']
    # Official MA ticket roster: Healey/Driscoll, Minogue/Oliver, James/Kittredge.
    # The Independent running mate was absent from the original LG roster.
    ma=byid['1957'];existing=db.query(Candidate).filter_by(race_id=ma.id).all()
    kittredge=next((c for c in existing if c.name=='Kayla Kittredge'),None)
    if kittredge is None:
        kittredge=Candidate(race_id=ma.id,name='Kayla Kittredge',party='IND',withdrawn=False,incumbent=False)
        db.add(kittredge);db.flush();counts['candidates_added']+=1
    for target,source,pairs,evidence in [(1957,1959,[(5600,5587),(5590,5598),(16022,kittredge.id)],
        'https://www.sec.state.ma.us/divisions/elections/research-and-statistics/2026-state-election-candidates.htm'),
        (1902,1897,[(4969,5037),(4970,5041)],'https://elections.wi.gov/')]:
        selected={}
        for a,b in pairs:
            ca=db.get(Candidate,a);cb=db.get(Candidate,b)
            if ca.race_id!=source or cb.race_id!=target:raise ValueError('joint ticket identity mismatch')
            selected[str(a)]=dict(candidate_id=b,db_name=cb.name)
        config['joint_tickets'][str(target)]=dict(source_race_id=source,fips=byid[str(target)].office.state_fips,choices=selected,evidence=evidence)
    config['review_required']=issues;config['counts']=dict(counts)
    # The live general-election feed and current published ballot coverage identify
    # Daniel J. Sullivan Jr. as nonpartisan; keep him distinct from incumbent Dan.
    candidate=db.get(Candidate,12655)
    if candidate is None or candidate.race_id!=1924 or candidate.race.office.state_fips!='02':
        raise ValueError('Alaska affiliation identity changed')
    candidate.party='NP'
    config['affiliation_resolutions']=[dict(candidate_id=12655,party='NP',source='https://civicapi.org/api/v2/race/86916'),
        dict(candidate_id=5359,party='DEM',source_label='DEM/NON',reason='Democratic governor with nonpartisan running mate')]
    return config


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,required=True);parser.add_argument('--config',type=Path,required=True)
    args=parser.parse_args();engine=create_engine('sqlite:///'+args.database.resolve().as_posix())
    with sessionmaker(bind=engine)() as db:
        config=build(db);db.commit()
    temp=args.config.with_suffix('.tmp');temp.write_text(json.dumps(config,indent=2,ensure_ascii=False),encoding='utf-8');temp.replace(args.config)
    print(json.dumps(dict(counts=config['counts'],races=len(config['races']),aliases=len(config['aliases']),joint_tickets=len(config['joint_tickets']),review=len(config['review_required'])),indent=2))
