"""Verified 2026 municipality imports; no new map controls or estimated votes.

python -m ingestion.municipal_expansion --dataset pa-primary [--apply]
python -m ingestion.municipal_expansion --dataset ny-monroe [--apply]
python -m ingestion.municipal_expansion --dataset ny-city [--apply]     (New York City boroughs, certified general returns)
python -m ingestion.municipal_expansion --dataset il-primary [--apply]

Dry-run is the default. Sources, exclusions and arithmetic are written to output.
Only existing races on the source election date are eligible. Primary parties,
districts, candidates and geographic identities must match independently.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy.orm import joinedload

from app.models.election import County, Office, OfficeType, Race
from ingestion import load_municipal_results as loader
from ingestion.clarity_municipal import norm, _snapshot_count

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / 'data/municipal_expansion_sources'
AUDIT = ROOT / 'output/audits/municipal_shading_2026-11-17'
PA_URL = 'https://www.pa.gov/content/dam/copapwp-pagov/en/dos/resources/voting-and-elections/bulk-data/2026-general-primary/er/electionreturns_2026_primary_precinctreturns.txt'
NY_INDEX = 'https://www.monroecounty.gov/elections-results'
# 'precinct' is a type word for Illinois counties whose Census county subdivisions are election precincts ("Blairsville Precinct"): the clerk's "BLAIRSVILLE 4" belongs to that one.
TYPE_WORDS = {'township', 'town', 'city', 'borough', 'village', 'charter', 'municipality', 'precinct'}
PA_TYPES = {'2': 'city', '4': 'township', '5': 'town', '6': 'borough'}
PA_OFFICES = {'GOV': OfficeType.GOVERNOR, 'LTG': OfficeType.LIEUTENANT_GOVERNOR,
              'USC': OfficeType.HOUSE, 'STS': OfficeType.STATE_LEG_UPPER, 'STH': OfficeType.STATE_LEG_LOWER}


def reporting_label(value):
    """Remove an explicit ballot-mode suffix, retaining the locality's name."""
    return re.sub(r'\s+(?:provisional|absentee|early(?: voting)?|mail(?: in)?|vote by mail|vbm)(?:\s+\d+[a-z]?)?$', '', norm(value))


def district_key(value):
    value = str(value or '').strip()
    return str(int(value)) if value.isdigit() else value.upper()


def party_key(value):
    value = str(value or '').upper()
    return {'DEMOCRATIC': 'DEM', 'DEMOCRAT': 'DEM', 'D': 'DEM', 'REPUBLICAN': 'REP', 'R': 'REP'}.get(value, value)


def vote_integer(value):
    if isinstance(value, bool):
        raise ValueError('Boolean is not a vote count')
    text = str(value).replace(',', '').strip()
    if not re.fullmatch(r'\d+', text):
        raise ValueError(f'Invalid nonnegative source vote count {text!r}')
    return int(text)


def person(value):
    value = re.sub(r'"[^"]*"', '', value)
    value = re.split(r'\s*/\s*|\s+\-\s+', value)[0]
    tokens = [t for t in norm(value).split() if t not in {'jr', 'sr', 'ii', 'iii', 'iv'}]
    # Initials printed as J.B. and JB identify the same published name.
    leading = []
    while tokens and len(tokens[0]) == 1:
        leading.append(tokens.pop(0))
    if leading:
        tokens.insert(0, ''.join(leading))
    return tokens


class MunicipalityIndex:
    def __init__(self, state):
        from app.geo.municipal_boundaries import state_path
        fc = json.loads(state_path(state).read_bytes())
        self.features = {f['properties']['fips']: f for f in fc['features']}
        self.items = defaultdict(list)
        for f in fc['features']:
            p = f['properties']
            text = re.sub(r'\bmc\s+(?=[a-z])', 'mc', norm(p['name'].split(' (')[0]))
            bare = ' '.join(t for t in text.split() if t not in TYPE_WORDS)
            self.items[p['county_fips']].append((p['fips'], bare, norm(p.get('kind', ''))))

    def resolve(self, county, name, kind=None):
        name = re.sub(r'\((?:USC|STS|STH)\s+\d+\)', '', name, flags=re.I)
        text = re.sub(r'\bmc\s+(?=[a-z])', 'mc', reporting_label(name))
        if kind is None:
            kinds = [w for w in text.split() if w in {'city', 'township', 'town', 'borough', 'village'}]
            if kinds:
                # "Neptune City Borough": City is part of the name;
                # Borough is the source's explicit legal type.
                kind = kinds[-1]
        # Explicit reporting suffixes only; never nearest-name matching.
        variants = {text, re.sub(r'\s+(?:ward|wd|district|dist|precinct|pct|ed|election district|[dwpx])\s*\d.*$', '', text),
                    re.sub(r'\s+\d+[a-z]?(?:\s+\d+[a-z]?)*$', '', text),
                    re.sub(r'\s+\d+[a-z]?\s+(?:ld|sd|ad|cd)\s+\d+$', '', text),
                    re.sub(r'\s+\d+(?:st|nd|rd|th)\s+(?:ward|district|precinct).*$', '', text),
                    re.split(r'\s+(?:x|w|d|p|ward|district|precinct)\s+', text, maxsplit=1)[0],
                    # "Algonquin ALG 24": the township, its three-letter code, the precinct number.
                    re.sub(r'\s+[a-z]{2,4}\s+\d+[a-z]?$', '', text)}
        variants |= {' '.join(t for t in v.split() if t not in TYPE_WORDS) for v in list(variants)}
        flat = {v.replace(' ', '') for v in variants}
        hits = {gid for gid, bare, k in self.items[county] if bare.replace(' ', '') in flat}
        if len(hits) > 1 and kind:
            hits = {gid for gid, bare, k in self.items[county] if gid in hits and k.split()[-1:] == [kind]}
        if not hits and len(self.items[county]) == 1:
            # A coterminous county/municipality (Philadelphia) legitimately
            # reports its wards without repeating the city's name.
            return self.items[county][0][0]
        return next(iter(hits)) if len(hits) == 1 else None


class RaceMatcher:
    def __init__(self, db, state, when):
        self.races = db.query(Race).join(Office).options(joinedload(Race.office), joinedload(Race.candidates)).filter(
            Office.state_fips == state, Race.election_date == when).all()
        self.aliases = {}
        alias_file = CACHE / 'candidate_aliases.json'
        if alias_file.exists():
            self.aliases = json.loads(alias_file.read_bytes()).get(state, {})

    def candidate(self, race, name, *, ticket=False):
        """The candidate a source's spelling names. A recorded alias counts only when the spelling itself names nobody in this race:
        one person can be listed under the source's spelling in one race and the alias's in another."""
        found = self._named(race, person(name), ticket)
        alias = self.aliases.get(' '.join(person(name)))
        if found is None and alias:
            return self._named(race, person(alias), ticket)
        return found

    def _named(self, race, key, ticket):
        exact =[c for c in race.candidates if not c.withdrawn and person(c.name) == key]
        if len(exact) == 1:
            return exact[0]
        hits = []
        for c in race.candidates:
            if c.withdrawn and race.election_type.value != 'PRIMARY':
                continue
            other = person(c.name)
            if key == other or (len(key) >= 2 and len(other) >= 2
                               and key[0] == other[0] and (other[-1] in key[1:4] if ticket else key[-1] == other[-1])):
                hits.append(c)
        if len(hits) > 1 and len({' '.join(person(c.name)) for c in hits}) == 1:
            return max(hits, key=lambda c: (_snapshot_count(c), c.id))
        return hits[0] if len(hits) == 1 else None

    def match(self, office, district, stage, party, choices, *, ticket=False):
        hits = []
        for r in self.races:
            if r.office.type != office or r.election_type.value != stage:
                continue
            if district is not None and district_key(r.office.district) != district_key(district):
                continue
            if stage == 'PRIMARY' and party_key(r.party) != party_key(party):
                continue
            mapping = {sid: self.candidate(r, name, ticket=ticket) for sid, name in choices.items()}
            if mapping and all(mapping.values()) and len({c.id for c in mapping.values()}) == len(mapping):
                hits.append((r, mapping))
        return hits[0] if len(hits) == 1 else (None, {})


def load_verified(db, rows, report, apply):
    from app.services import municipal_service
    latest = {race: municipal_service.best_by_municipality(db, race) for race in {r['race_id'] for r in rows}}
    keep = []
    for row in rows:
        previous = latest[row['race_id']].get(row['geoid'])
        if previous and previous[0].source_name != row['source_name']:
            continue
        keep.append(row)
    report['existing_provider_rows_preserved'] = len(rows) - len(keep)
    rows = keep
    checked = loader.load_rows(db, rows, dry_run=True)
    report['loader'] = checked
    if checked['rejected']:
        raise ValueError('Municipal loader rejected rows: ' + '; '.join(checked['rejected'][:5]))
    if apply and rows:
        # Release the read transaction before taking SQLite's write lock.
        # The loader receives primitive IDs, not ORM instances.
        db.rollback()
        db.expunge_all()
        report['loader'] = loader.load_rows(db, rows)
    report['applied'] = apply
    return report


def pa_primary(db):
    path = CACHE / 'pa_primary_2026.txt'
    if not path.exists():
        r = httpx.get(PA_URL, follow_redirects=True, timeout=60)
        r.raise_for_status()
        path.write_bytes(r.content)
    raw = list(csv.reader(io.StringIO(path.read_text(encoding='utf-8-sig'))))
    if any(len(r) != 37 or r[0:2] != ['2026', 'P'] for r in raw):
        raise ValueError('Unexpected Pennsylvania schema or election')
    index = MunicipalityIndex('42')
    matcher = RaceMatcher(db, '42', date(2026, 5, 19))
    # The state supplies a county-local MCD identity separately from its
    # precinct display name. One verified name match identifies that MCD's
    # other wards too. Conflicting matches reject the entire MCD.
    mcd_hits = defaultdict(set)
    for r in raw:
        county = '42' + r[29].zfill(3)
        gid = index.resolve(county, r[22], PA_TYPES.get(r[21]))
        if gid and r[28] not in ('', '0'):
            mcd_hits[(county, r[28])].add(gid)
    mcd_map = {k: next(iter(v)) for k, v in mcd_hits.items() if len(v) == 1}
    contests = defaultdict(list)
    for r in raw:
        if r[8] in PA_OFFICES:
            contests[(r[8], r[5], r[9])].append(r)
    report = {'dataset': 'pa-primary', 'source_url': PA_URL, 'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
              'source_rows': len(raw), 'mcd_crosswalk': {':'.join(k): v for k, v in mcd_map.items()},
              'ambiguous_mcds': [list(k) for k, v in mcd_hits.items() if len(v) > 1],
              'contests': [], 'unmatched_municipalities': [], 'unmatched_races': []}
    output = []
    for (code, district, party), records in contests.items():
        choices = {r[10]: ' '.join(x for x in (r[12], r[13], r[11], r[14]) if x) for r in records}
        choices = {k: v for k, v in choices.items() if not re.search(r'write.?in', v, re.I)}
        office = PA_OFFICES[code]
        race, candidates = matcher.match(office, district if code in {'USC', 'STS', 'STH'} else None,
                                         'PRIMARY', party, choices)
        if not race:
            report['unmatched_races'].append({'office': code, 'district': district, 'party': party, 'choices': choices})
            continue
        units = defaultdict(Counter)
        errors = []
        seen = set()
        precinct_choices = defaultdict(set)
        precinct_municipality = {}
        for r in records:
            county = '42' + r[29].zfill(3)
            # County code and FIPS are separate source fields. The readme's
            # FIPS suffix is authoritative; no alphabetical FIPS inference.
            key = (r[2], r[3], r[10])
            if key in seen:
                raise ValueError(f'Duplicate Pennsylvania source row: {key}')
            seen.add(key)
            geoid = mcd_map.get((county, r[28]))
            if geoid is None:
                errors.append({'county_fips': county, 'name': r[22], 'type': r[21], 'votes': int(r[15])})
                continue
            if int(r[15]) < 0:
                raise ValueError('Negative source votes')
            units[geoid][r[10]] += int(r[15])
            precinct_choices[(county, r[3])].add(r[10])
            precinct_municipality[(county, r[3])] = geoid
        report['unmatched_municipalities'].extend(errors)
        # The state file contains candidate vote totals, not ballot turnout.
        incomplete = {precinct_municipality[k] for k, v in precinct_choices.items() if not set(choices).issubset(v)}
        for gid, votes in units.items():
            if gid in incomplete or not set(choices).issubset(votes):
                continue
            total = sum(votes.values())
            for sid, candidate in candidates.items():
                output.append({'race_id': race.id, 'candidate_id': candidate.id, 'geoid': gid, 'votes': votes[sid],
                               'total_votes': total, 'pct_reporting': 1, 'is_final': False,
                               'source_name': 'Pennsylvania DOS 2026 primary municipal returns', 'source_url': PA_URL})
        report['contests'].append({'race_id': race.id, 'office': code, 'district': district, 'party': party,
                                   'municipalities': len(units), 'source_votes': sum(int(r[15]) for r in records),
                                   'mapped_votes': sum(sum(v.values()) for v in units.values()),
                                   'unmatched_votes': sum(e['votes'] for e in errors), 'incomplete_municipalities': sorted(incomplete)})
    return output, report


def monroe_crosswalk(index):
    import openpyxl
    matrix_path = CACHE / 'monroe_lted_matrix.xlsx'
    codes = json.loads((CACHE / 'monroe_town_codes.json').read_bytes())['town_codes']
    book = openpyxl.load_workbook(matrix_path, read_only=True, data_only=True)
    result = {}
    for row in book.worksheets[0].iter_rows(min_row=2, values_only=True):
        if row[0] is None:
            continue
        code = str(row[3]).zfill(3)
        if code not in codes:
            raise ValueError(f'Unknown official Monroe town code {code}')
        name = codes[code]
        gid = index.resolve('36055', name, 'city' if name == 'Rochester' else 'town')
        if gid is None:
            raise ValueError(f'Monroe town not found on map: {name}')
        key = str(row[0]).zfill(5)
        if key in result:
            raise ValueError(f'Duplicate Monroe LTED {key}')
        result[key] = gid
    book.close()
    return result


def monroe_scope(filename):
    text = Path(filename).stem
    if re.search(r' - Gov$', text, re.I):
        return OfficeType.GOVERNOR, None
    if re.search(r' - AG$', text, re.I):
        return OfficeType.ATTORNEY_GENERAL, None
    m = re.search(r' - (?:(?:DEM|REP)\s+)?(CD|SD|AD)(\d+)$', text, re.I)
    if m:
        return {'CD': OfficeType.HOUSE, 'SD': OfficeType.STATE_LEG_UPPER, 'AD': OfficeType.STATE_LEG_LOWER}[m[1].upper()], m[2]
    if re.search(r'Comptroller', text, re.I):
        return OfficeType.OTHER_STATEWIDE, 'comptroller'
    # The primary workbooks are named by the office as the board prints it: "Representative in Congress - 25th Dist", "State Senator - 54th Dist", "Member of Assembly - 130th Dist".
    m = re.search(r'(Representative in Congress|State Senator|Member of Assembly) - (\d+)(?:st|nd|rd|th) Dist\.?$', text, re.I)
    if m:
        return {'representative in congress': OfficeType.HOUSE, 'state senator': OfficeType.STATE_LEG_UPPER, 'member of assembly': OfficeType.STATE_LEG_LOWER}[m[1].lower()], m[2]
    return None


def ny_monroe(db):
    import openpyxl
    index = MunicipalityIndex('36')
    crosswalk = monroe_crosswalk(index)
    report = {'dataset': 'ny-monroe', 'source_url': NY_INDEX, 'contests': [], 'unmatched_races': [], 'rejected': [], 'ballot_accounting_notes': []}
    output = []
    source_dir = ROOT / 'output/research/municipality_results_2026-11-17'
    for stage, when, filename in [('GENERAL', date(2026, 11, 3), 'ny_monroe_general.zip'),
                                  ('PRIMARY', date(2026, 6, 23), 'ny_monroe_primary.zip')]:
        matcher = RaceMatcher(db, '36', when)
        with zipfile.ZipFile(source_dir / filename) as archive:
            for name in archive.namelist():
                if not name.lower().endswith('.xlsx'):
                    continue
                scope = monroe_scope(name)
                if not scope:
                    continue
                office, district = scope
                if district == 'comptroller':
                    # OTHER_STATEWIDE may include unrelated statewide offices;
                    # restrict it to the explicitly named comptroller office.
                    matcher_subset = [r for r in matcher.races if 'comptroller' in norm(r.office.title)]
                else:
                    matcher_subset = matcher.races
                workbook = openpyxl.load_workbook(io.BytesIO(archive.read(name)), read_only=True, data_only=True, keep_links=False)
                rows = list(workbook.worksheets[0].iter_rows(values_only=True))
                workbook.close()
                header = [str(x or '').strip() for x in rows[0]]
                if header[:2] != ['LTED', 'PRECINCT']:
                    report['rejected'].append({'file': name, 'reason': 'unexpected workbook schema'})
                    continue
                party_match = re.search(r' - (DEM|REP) ', name, re.I)
                party = party_match[1].upper() if party_match else None
                choices = {}
                exclusions = {'LTED', 'PRECINCT', 'Total', 'DEM', 'REP', 'CON', 'WOR', 'FED', 'WI', 'OV', 'UV'}
                for i, h in enumerate(header):
                    if h and h not in exclusions:
                        choices[i] = re.sub(r'^[A-Z]{2,4}\s+', '', h) if stage == 'GENERAL' else h
                # General NY returns print fusion lines separately. Match each
                # line to a person first, then sum that person's lines once.
                hits = []
                for race in matcher_subset:
                    if race.office.type != office or race.election_type.value != stage:
                        continue
                    if district not in (None, 'comptroller') and district_key(race.office.district) != district_key(district):
                        continue
                    if stage == 'PRIMARY' and party_key(race.party) != party_key(party):
                        continue
                    mapping = {i: matcher.candidate(race, n, ticket=office == OfficeType.GOVERNOR) for i, n in choices.items()}
                    if mapping and all(mapping.values()):
                        hits.append((race, mapping))
                if len(hits) != 1:
                    report['unmatched_races'].append({'file': name, 'choices': choices, 'matches': len(hits)})
                    continue
                race, mapping = hits[0]
                units = defaultdict(Counter)
                denominators = Counter()
                seen = set()
                invalid = []
                source_totals = Counter()
                for row in rows[1:]:
                    if row[0] is None or str(row[0]).strip().lower() in {'total', 'totals', 'grand total'}:
                        continue
                    lted = str(row[0]).zfill(5)
                    if lted in seen:
                        invalid.append(f'duplicate LTED {lted}')
                        continue
                    seen.add(lted)
                    gid = crosswalk.get(lted)
                    if gid is None:
                        invalid.append(f'unknown LTED {lted}')
                        continue
                    for i, candidate in mapping.items():
                        value = int(row[i] or 0)
                        if value < 0:
                            raise ValueError('Negative Monroe vote count')
                        units[gid][candidate.id] += value
                        source_totals[candidate.id] += value
                    if 'Total' in header:
                        valid_votes = sum(int(row[i] or 0) for i in mapping)
                        valid_votes += int(row[header.index('WI')] or 0) if 'WI' in header else 0
                        ballot_ceiling = int(row[header.index('Total')] or 0)
                        ballot_ceiling += int(row[header.index('FED')] or 0) if 'FED' in header else 0
                        if valid_votes > ballot_ceiling:
                            invalid.append(f'candidate votes exceed source ballots for LTED {lted}')
                        listed = valid_votes + sum(int(row[header.index(label)] or 0) for label in ('OV', 'UV') if label in header)
                        if listed != ballot_ceiling:
                            report['ballot_accounting_notes'].append({'file': name, 'lted': lted,
                                'listed_ballots': listed, 'ballot_ceiling': ballot_ceiling,
                                'note': 'Turnout includes ballot eligibility differences; no votes allocated from the difference'})
                    # Total also contains under/overvotes. They are ballots,
                    # not candidate votes, and never enter vote-share totals.
                    denominators[gid] += sum(int(row[i] or 0) for i in mapping)
                    if 'WI' in header:
                        denominators[gid] += int(row[header.index('WI')] or 0)
                if invalid:
                    report['rejected'].append({'file': name, 'reason': 'unverified reporting units', 'details': invalid})
                    continue
                for gid, votes in units.items():
                    for cid, value in votes.items():
                        output.append({'race_id': race.id, 'geoid': gid, 'candidate_id': cid, 'votes': value,
                                       'total_votes': denominators[gid], 'pct_reporting': 1, 'is_final': False,
                                       'source_name': f'Monroe County NY 2026 {stage.lower()} municipal returns', 'source_url': NY_INDEX})
                report['contests'].append({'file': name, 'race_id': race.id, 'stage': stage, 'municipalities': len(units),
                                           'reporting_units': len(seen), 'candidate_totals': dict(source_totals)})
    return output, report


def illinois_scope(title):
    text = norm(title)
    district = re.search(r'\b(\d+)(?:st|nd|rd|th)?\b', text)
    if 'united states senator' in text or 'u s senat' in text:
        return OfficeType.SENATE, None
    if 'congress' in text and district:
        return OfficeType.HOUSE, district[1]
    if 'governor' in text:
        return OfficeType.GOVERNOR, None
    # norm() drops the filler word "of": the SBE's "SECRETARY OF STATE" reads "secretary state" here.
    for label, office in [('attorney general', OfficeType.ATTORNEY_GENERAL), ('secretary of state', OfficeType.SECRETARY_OF_STATE),
                          ('secretary state', OfficeType.SECRETARY_OF_STATE)]:
        if label in text:
            return office, None
    if 'senat' in text and district:
        return OfficeType.STATE_LEG_UPPER, district[1]
    if 'representative' in text and district:
        return OfficeType.STATE_LEG_LOWER, district[1]
    if 'comptroller' in text or 'treasurer' in text:
        return OfficeType.OTHER_STATEWIDE, 'comptroller' if 'comptroller' in text else 'treasurer'
    return None


IL_NOBODY = re.compile(r'\bno (?:valid )?candi|^blank|^n/?a$|^none$', re.I)        # "NO CANDIDATE FILED", "Blank Ballots": not a person
IL_MINOR = 0.01


def il_statewide_shares(paths):
    """(contest, party) -> {printed name: its share of that contest's votes across every authority's file}."""
    totals = defaultdict(Counter)
    for path in paths:
        with path.open(encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f):
                if not re.search(r'over.?votes|under.?votes|total', row['CandidateName'], re.I):
                    totals[(norm(row['ContestName']), party_key(row['PartyName']))][' '.join(person(row['CandidateName']))] += int(row['VoteCount'])
    return {key: {name: votes / (sum(names.values()) or 1) for name, votes in names.items()} for key, names in totals.items()}


def il_primary(db):
    import concurrent.futures
    from urllib.parse import urlsplit, unquote
    source_list = json.loads((ROOT / 'ingestion/municipal_results_sources_2026.json').read_bytes())['states']['IL']['primary']['downloads']
    directory = CACHE / 'il_primary'
    directory.mkdir(parents=True, exist_ok=True)
    def download(item):
        authority, url = item
        path = directory / unquote(Path(urlsplit(url).path).name)
        try:
            if not path.exists():
                response = httpx.get(url, follow_redirects=True, timeout=30, headers={'User-Agent': 'Mozilla/5.0'})
                response.raise_for_status()
                first = next(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))), [])
                if not {'JurisdictionID', 'CandidateName', 'PrecinctName', 'VoteCount'}.issubset(first):
                    raise ValueError('Expected the state precinct CSV, not an HTML page')
                staged = path.with_suffix('.tmp')
                staged.write_bytes(response.content)
                staged.replace(path)
            return authority, url, path, None
        except Exception as exc:
            return authority, url, path, str(exc)[:250]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        files = list(pool.map(download, source_list.items()))
    index = MunicipalityIndex('17')
    matcher = RaceMatcher(db, '17', date(2026, 3, 17))
    shares = il_statewide_shares([path for _, _, path, error in files if not error])
    counties = [(norm(c.name.removesuffix(' County')), c.fips) for c in db.query(County).filter(County.state_fips == '17')]
    report = {'dataset': 'il-primary', 'sources': [], 'contests': [], 'unmatched_races': [], 'unmatched_municipalities': []}
    output = []
    for authority, url, path, error in files:
        source = {'authority': authority, 'url': url, 'file': str(path)}
        report['sources'].append(source)
        if error:
            source['error'] = error
            continue
        name = norm(authority)
        hits = [(n, fips) for n, fips in counties if name == n or name.endswith(' ' + n)
                or name.replace(' ', '') == n.replace(' ', '')]
        if len(hits) != 1:
            source['error'] = 'County not unambiguously identified by official directory label'
            continue
        county_name, county = hits[0]
        city = None
        if name.startswith('city '):
            city_name = name.removeprefix('city ').removeprefix('of ').removesuffix(' ' + county_name)
            city_hits = [gid for gid, bare, kind in index.items[county] if bare == city_name and kind == 'city']
            if len(city_hits) != 1:
                source['error'] = 'City election authority does not match one whole city polygon; no township allocation'
                continue
            city = city_hits[0]
        with path.open(encoding='utf-8-sig', newline='') as f:
            records = list(csv.DictReader(f))
        source.update(rows=len(records), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        contests = defaultdict(list)
        for row in records:
            if re.search(r'over.?votes|under.?votes|total', row['CandidateName'], re.I):
                continue
            contests[(row['EISContestID'], party_key(row['PartyName']))].append(row)
        for (_, party), records in contests.items():
            title = records[0]['ContestName']
            scope = illinois_scope(title)
            if not scope:
                continue
            office, district = scope
            choices = {r['EISCandidateID']: r['CandidateName'] for r in records
                       if not re.search(r'write.?in|scatter', r['CandidateName'], re.I) and not IL_NOBODY.search(r['CandidateName'].strip())}
            # A write-in or a misspelling with under 1% statewide that no race lists stays part of each town's total, without a row of its own.
            statewide = shares.get((norm(title), party), {})
            unlisted = {sid: name for sid, name in choices.items() if statewide.get(' '.join(person(name)), 0) < IL_MINOR
                        and not any(matcher.candidate(r, name, ticket=office == OfficeType.GOVERNOR) for r in matcher.races
                                    if r.office.type == office and party_key(r.party) == party)}
            county_votes = sum(int(r['VoteCount']) for r in records) or 1
            if any(sum(int(r['VoteCount']) for r in records if r['EISCandidateID'] == sid) >= IL_MINOR * county_votes for sid in unlisted):
                report['unmatched_races'].append({'authority': authority, 'contest': title, 'party': party, 'reason': 'an unlisted name has 1% or more here'})
                continue
            choices = {sid: name for sid, name in choices.items() if sid not in unlisted}
            race, candidates = matcher.match(office, None if district in ('treasurer', 'comptroller') else district,
                                             'PRIMARY', party, choices, ticket=office == OfficeType.GOVERNOR)
            if race and district in ('treasurer', 'comptroller') and district not in norm(race.office.title):
                race = None
            if not race:
                report['unmatched_races'].append({'authority': authority, 'contest': title, 'party': party})
                continue
            units = defaultdict(Counter)
            source_total = 0
            seen = set()
            reporting_choices = defaultdict(set)
            reporting_geoids = {}
            errors = []
            for r in records:
                value = int(r['VoteCount'])
                if value < 0:
                    raise ValueError('Negative Illinois vote count')
                source_total += value
                key = (r['PrecinctName'], r['EISCandidateID'])
                if key in seen:
                    raise ValueError(f'Duplicate Illinois candidate/precinct {authority}: {key}')
                seen.add(key)
                gid = city or index.resolve(county, r['PrecinctName'])
                if gid is None:
                    errors.append({'authority': authority, 'name': r['PrecinctName'], 'votes': value})
                    continue
                units[gid][r['EISCandidateID']] += value
                reporting_choices[r['PrecinctName']].add(r['EISCandidateID'])
                reporting_geoids[r['PrecinctName']] = gid
            incomplete = {reporting_geoids[p] for p, c in reporting_choices.items() if not set(choices).issubset(c)}
            # A named reporting unit that we cannot map may be another part
            # of an otherwise matched town. Exclude that town, rather than
            # presenting its remaining precincts as a complete return. This
            # prefix check only excludes data; it never assigns any votes.
            for error in errors:
                text = ' '.join(t for t in norm(error['name']).split() if t not in TYPE_WORDS)
                incomplete |= {gid for gid, bare, _ in index.items[county]
                               if text == bare or text.startswith(bare + ' ')}
            report['unmatched_municipalities'].extend(errors)
            for gid, votes in units.items():
                if gid in incomplete:
                    continue
                for sid, c in candidates.items():
                    output.append({'race_id': race.id, 'candidate_id': c.id, 'geoid': gid, 'votes': votes[sid],
                                   'total_votes': sum(votes.values()), 'pct_reporting': 1, 'is_final': False,
                                   'source_name': 'Illinois SBE 2026 primary ' + authority, 'source_url': url})
            report['contests'].append({'authority': authority, 'race_id': race.id, 'contest': title,
                                       'source_votes': source_total, 'mapped_votes': sum(sum(v.values()) for v in units.values()),
                                       'unassigned_votes': sum(x['votes'] for x in errors), 'incomplete_municipalities': sorted(incomplete)})
    return output, report


def clarity_expansion(db, state='NJ'):
    import concurrent.futures
    from ingestion.clarity_municipal import event_kind, fetch_event, is_write_in, office_types_for, HEADERS
    states = {'NJ': '34', 'IL': '17'}
    inventory = json.loads((ROOT / 'data/municipal_sources_inventory.json').read_bytes())
    entries = [e for e in inventory if e['state'] == state and e.get('platform') == 'clarity' and e.get('elections')]
    by_county = {e['county_fips']: e for e in entries}
    if state == 'NJ':
        directory = json.loads((ROOT / 'ingestion/municipal_results_sources_2026.json').read_bytes())['states']['NJ']['counties']
        for county in directory:
            match = re.search(r'/NJ/([^/]+)/(\d+)/', county.get('officialGeneralEntrypoint', '') + '/')
            if not match:
                continue
            entry = by_county.setdefault(county['countyFips'], {'state': state, 'county': county['county'],
                'county_fips': county['countyFips'], 'slug': match[1], 'elections': []})
            if match[2] not in {e['eid'] for e in entry['elections']}:
                entry['elections'].append({'eid': match[2], 'name': '2026 General Election', 'date': '11/3/2026 12:00:00 AM'})
    jobs = [(entry, event) for entry in by_county.values() for event in entry['elections']
            if event_kind(event['name']) in {'GENERAL', 'PRIMARY'} and '2026' in event['date']]
    def fetch(job):
        entry, event = job
        try:
            with httpx.Client(timeout=25, follow_redirects=True, headers=HEADERS) as client:
                data = fetch_event(client, state, entry['slug'], event['eid'])
            return entry, event, data, None
        except Exception as exc:
            return entry, event, None, str(exc)[:250]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        sources = list(pool.map(fetch, jobs))
    report = {'dataset': state.lower() + '-clarity', 'sources': [], 'contests': [], 'rejected': []}
    output = []
    municipal_index = MunicipalityIndex(states[state])
    aliases_path = CACHE / 'municipality_aliases.json'
    aliases = json.loads(aliases_path.read_bytes()) if aliases_path.exists() else {}
    for entry, event, data, error in sources:
        kind = event_kind(event['name'])
        url = f"https://results.enr.clarityelections.com/{state}/{entry['slug']}/{event['eid']}/"
        source = {'county': entry['county'], 'url': url, 'kind': kind, 'date': event['date']}
        report['sources'].append(source)
        if error:
            source['error'] = error
            continue
        when = datetime.strptime(event['date'].split()[0], '%m/%d/%Y').date()
        matcher = RaceMatcher(db, states[state], when)
        county = entry['county_fips']
        county_aliases = aliases.get(county, {})
        for alias in county_aliases.values():
            feature = municipal_index.features.get(alias['geoid'])
            if not feature or feature['properties']['county_fips'] != county or not alias.get('source_url'):
                raise ValueError('Municipal aliases require county-matched geography and official evidence')
        summary, details = data
        seen_contests = set()
        claimed = set()
        for contest in summary:
            fingerprint = (contest['C'], tuple(contest['CH']), tuple(contest['V']))
            if fingerprint in seen_contests:
                continue
            seen_contests.add(fingerprint)
            offices = office_types_for(contest['C'])
            if len(offices) != 1:
                continue
            office = next(iter(offices))
            number = re.search(r'\b(\d+)(?:st|nd|rd|th)?\b', contest['C'])
            district = number[1] if office == OfficeType.HOUSE and number else None
            choices = {i: n for i, n in enumerate(contest['CH']) if not is_write_in(n)}
            codes = {party_key(p) for i, p in enumerate(contest.get('P', [])) if i in choices and p}
            party = next(iter(codes)) if len(codes) == 1 else None
            if kind == 'PRIMARY' and not party:
                m = re.search(r'\b(DEM|REP|DEMOCRATIC|REPUBLICAN)\b', contest['C'], re.I)
                party = party_key(m[1]) if m else None
            race, candidates = matcher.match(office, district, kind, party, choices, ticket=office == OfficeType.GOVERNOR)
            if not race:
                report['rejected'].append({'county': entry['county'], 'contest': contest['C'], 'reason': 'no unique complete candidate/date/office match'})
                continue
            if race.id in claimed:
                # Never let two distinct source contests silently overwrite
                # each other under one application race.
                raise ValueError(f"Multiple {entry['county']} source contests match race {race.id}")
            claimed.add(race.id)
            detail = details.get(contest['K'])
            if not detail or len(detail['P']) != len(detail['V']):
                report['rejected'].append({'county': entry['county'], 'contest': contest['C'], 'reason': 'no complete reporting-unit table'})
                continue
            try:
                totals = [vote_integer(v) for v in contest['V']]
                vectors = [[vote_integer(v) for v in vector] for vector in detail['V']]
            except ValueError as exc:
                report['rejected'].append({'county': entry['county'], 'contest': contest['C'],
                    'reason': f'source withholds or omits vote counts: {exc}'})
                continue
            if any(len(v) != len(totals) for v in detail['V']):
                raise ValueError('Clarity candidate vector width differs from summary')
            summed = [sum(v[i] for v in vectors) for i in range(len(totals))]
            if summed != totals:
                report['rejected'].append({'county': entry['county'], 'contest': contest['C'], 'reason': 'precinct sums do not reconcile to source county totals'})
                continue
            units = defaultdict(lambda: [0] * len(totals))
            unmatched = []
            for label, votes in zip(detail['P'], vectors):
                gid = municipal_index.resolve(county, label)
                if gid is None:
                    base = re.sub(r'\s+\d+[a-z]?(?:\s+\d+[a-z]?)*$', '', reporting_label(label))
                    gid = county_aliases.get(base, {}).get('geoid')
                if gid is None:
                    if any(votes):
                        unmatched.append({'label': label, 'votes': sum(votes)})
                    continue
                if any(v < 0 for v in votes):
                    raise ValueError('Negative Clarity vote count')
                units[gid] = [a + b for a, b in zip(units[gid], votes)]
            if sum(x['votes'] for x in unmatched) > 0.005 * max(1, sum(totals)):
                report['rejected'].append({'county': entry['county'], 'contest': contest['C'],
                    'reason': 'unassigned source votes exceed 0.5 percent; no approximate allocation', 'unassigned': unmatched})
                continue
            incomplete = set()
            for unknown in unmatched:
                text = norm(unknown['label']).replace(' ', '')
                incomplete |= {gid for gid, bare, _ in municipal_index.items[county]
                               if len(bare) >= 3 and text.startswith(bare.replace(' ', ''))}
            progress = min(1, int(contest['PR']) / int(contest['TP'])) if int(contest.get('TP') or 0) else 0
            for gid, votes in units.items():
                if gid in incomplete:
                    continue
                for sid, candidate in candidates.items():
                    output.append({'race_id': race.id, 'candidate_id': candidate.id, 'geoid': gid, 'votes': votes[sid],
                                   'total_votes': sum(votes), 'pct_reporting': progress, 'is_final': False,
                                   'source_name': f'{state} {entry["county"]} 2026 {kind.lower()} verified municipal returns', 'source_url': url})
            report['contests'].append({'county': entry['county'], 'race_id': race.id, 'kind': kind,
                'municipalities': len(units), 'unassigned': unmatched, 'source_votes': sum(totals),
                'mapped_votes': sum(sum(v) for v in units.values())})
    return output, report


NYC_PAGE = 'https://vote.nyc/page/election-results-summary'
NYC_BOROUGHS = {'001': ('New York', '36061'), '002': ('Bronx', '36005'), '003': ('Kings', '36047'),
                '004': ('Queens', '36081'), '005': ('Richmond', '36085')}
NYC_OFFICES = {'005': (OfficeType.GOVERNOR, None), '006': (OfficeType.OTHER_STATEWIDE, 'comptroller'),
               '007': (OfficeType.ATTORNEY_GENERAL, None), '016': (OfficeType.HOUSE, True),
               '017': (OfficeType.STATE_LEG_UPPER, True), '019': (OfficeType.STATE_LEG_LOWER, True)}
NYC_HEADINGS = ['AD', 'ED', 'County', 'EDAD Status', 'Event', 'Party/Independent Body', 'Office/Position Title',
                'District Key', 'VoteFor', 'Unit Name', 'Tally']
# Ballots by method: counts of ballots cast, never of any candidate's votes.
NYC_BALLOT_COUNTS = {'Public Counter', 'Manually Counted Emergency', 'Absentee / Military', 'Federal', 'Affidavit',
                     'Emergency'}


def nyc_ed_totals(text, borough):
    """One borough's election-district CSV, summed per ballot line. Every row repeats the eleven headings before its values."""
    lines = Counter()
    seen = set()
    for row in csv.reader(io.StringIO(text)):
        if len(row) != 22 or row[:11] != NYC_HEADINGS:
            raise ValueError('Unexpected New York City election-district layout')
        value = dict(zip(NYC_HEADINGS, row[11:]))
        if value['Event'] != 'General Election 2026 - 11/03/2026' or value['County'] != borough:
            raise ValueError('File belongs to another election or borough')
        key = (value['AD'], value['ED'], value['Unit Name'])
        if key in seen:
            raise ValueError(f'Duplicate New York City reporting line {key}')
        seen.add(key)
        label = ' '.join(value['Unit Name'].split())
        if label in NYC_BALLOT_COUNTS:
            continue
        if label != 'Scattered' and not re.fullmatch(r'.+\([^()]+\)', label):
            raise ValueError(f'Unrecognised New York City line {label!r}')
        lines[label] += vote_integer(value['Tally'])
    if not lines:
        raise ValueError('No candidate lines in the New York City file')
    return lines


def nyc_certified_total(text, borough):
    """The borough's total votes for the contest, from the Board's statement and return "for Certification"."""
    totals = set()
    for row in csv.reader(io.StringIO(text)):
        cells = [c for c in row if c.strip()]
        if not any('for Certification' in c for c in cells):
            raise ValueError('Not a certification statement')
        for i, cell in enumerate(cells):
            # A long total section runs over several pages; only its last page prints "Total Votes".
            if cell.startswith('Total for ') and cell.endswith(f' - {borough} County') and 'Total Votes' in cells[i:]:
                totals.add(vote_integer(cells[cells.index('Total Votes', i) + 1]))
    if len(totals) != 1:
        raise ValueError(f'No single certified total for {borough}')
    return totals.pop()


def ny_city(db):
    """New York City's certified November returns: each borough is one municipality, summed over its election districts."""
    import html
    import time
    from urllib.parse import quote
    from ingestion.municipal_county_import import candidate_columns
    directory = CACHE / 'nyc_general_2026'
    directory.mkdir(parents=True, exist_ok=True)
    index = MunicipalityIndex('36')
    matcher = RaceMatcher(db, '36', date(2026, 11, 3))
    report = {'dataset': 'ny-city', 'source_url': NYC_PAGE, 'contests': [], 'unmatched_races': [], 'rejected': []}
    output = []
    with httpx.Client(timeout=60, follow_redirects=True, headers={'User-Agent': 'Mozilla/5.0'}) as client:
        page = client.get(NYC_PAGE)
        page.raise_for_status()
        links = [html.unescape(link) for link in re.findall(r'href="([^"]*/20261103General Election/[^"]+ EDLevel\.csv)"', page.text)]

        def read(link):
            path = directory / link.rsplit('/', 1)[1]
            if not path.exists():
                response = client.get('https://vote.nyc' + quote(link))
                response.raise_for_status()
                if response.content.lstrip()[:1] == b'<':
                    raise ValueError('Expected a CSV, not an HTML page')
                staged = path.with_suffix('.tmp')
                staged.write_bytes(response.content)
                staged.replace(path)
                time.sleep(0.2)
            return path.read_text(encoding='utf-8-sig')

        for link in sorted(set(links)):
            filename = link.rsplit('/', 1)[1]
            if filename[:3] not in NYC_BOROUGHS or filename[3:6] not in NYC_OFFICES:
                continue
            borough, county = NYC_BOROUGHS[filename[:3]]
            office, district = NYC_OFFICES[filename[3:6]]
            if district is True:
                district = str(int(filename[6:11]))
            try:
                lines = nyc_ed_totals(read(link), borough)
                certified = nyc_certified_total(read(link.replace(' EDLevel.csv', ' Recap.csv')), borough)
                if sum(lines.values()) != certified:
                    raise ValueError(f'Election districts sum to {sum(lines.values())}, the certified total is {certified}')
            except (httpx.HTTPError, ValueError) as exc:
                report['rejected'].append({'file': filename, 'reason': str(exc)[:250]})
                continue
            labels = list(lines)
            choices = [{'name': re.sub(r'\s*\([^()]+\)$', '', label), 'write_in': label == 'Scattered'} for label in labels]
            race, columns = candidate_columns(matcher, (office, district), 'GENERAL', choices)
            if not race:
                report['unmatched_races'].append({'file': filename, 'lines': labels})
                continue
            geoid = index.items[county][0][0]
            if len(index.items[county]) != 1:
                raise ValueError(f'{borough} is expected to be one municipality')
            votes = {cid: sum(lines[labels[i]] for i in indices) for cid, indices in columns.items()}
            if certified - sum(votes.values()) > max(votes.values()):
                report['rejected'].append({'file': filename, 'reason': 'Most votes are for choices this race does not list'})
                continue
            for cid, value in votes.items():
                output.append({'race_id': race.id, 'candidate_id': cid, 'geoid': geoid, 'votes': value,
                               'total_votes': certified, 'pct_reporting': 1, 'is_final': False,
                               'source_name': f'NYC Board of Elections 2026 general certified returns ({borough})',
                               'source_url': NYC_PAGE})
            report['contests'].append({'file': filename, 'race_id': race.id, 'borough': borough, 'total_votes': certified,
                                       'candidate_votes': votes})
    return output, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', choices=['pa-primary', 'ny-monroe', 'ny-city', 'il-primary', 'nj-clarity', 'il-clarity'], required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    from app.db import SessionLocal
    with SessionLocal() as db:
        rows, report = {'pa-primary': pa_primary, 'ny-monroe': ny_monroe, 'ny-city': ny_city, 'il-primary': il_primary,
                        'nj-clarity': lambda d: clarity_expansion(d, 'NJ'),
                        'il-clarity': lambda d: clarity_expansion(d, 'IL')}[args.dataset](db)
        report['generated_at'] = datetime.now(timezone.utc).isoformat()
        report = load_verified(db, rows, report, args.apply)
    AUDIT.mkdir(parents=True, exist_ok=True)
    path = AUDIT / f'{args.dataset}_{"applied" if args.apply else "dry_run"}.json'
    path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(args.dataset, report['loader']['loaded'], 'candidate/municipality records;', len(report['loader']['races']), 'races')
    print('Report:', path)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
