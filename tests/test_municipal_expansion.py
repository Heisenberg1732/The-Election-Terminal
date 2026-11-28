"""Exact municipal identity, source completeness, and fusion ballot arithmetic."""
import io
import json
import zipfile
from datetime import date, datetime, timezone

import openpyxl
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.geo import municipal_boundaries
from app.models.election import Base, Candidate, ElectionType, MunicipalSnapshot, Office, OfficeType, Race
from ingestion import load_municipal_results as loader
from ingestion import municipal_expansion as expansion


@pytest.fixture
def world(tmp_path, monkeypatch):
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    def geometry(state):
        county = state + ('001' if state == '42' else '055')
        features = []
        for code, name, kind in [('00001', 'First', 'township' if state == '42' else 'town'), ('00002', 'Other', 'town')]:
            features.append({'type': 'Feature', 'geometry': {'type': 'Polygon', 'coordinates': [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]]},
                             'properties': {'fips': county + code, 'name': name + ' ' + kind.title(), 'kind': kind, 'county_fips': county, 'county_name': 'Test'}})
        path = tmp_path / f'{state}.json'
        path.write_text(json.dumps({'type': 'FeatureCollection', 'features': features}), encoding='utf-8')
        return path
    for state in ('42', '36'):
        geometry(state)
    monkeypatch.setattr(municipal_boundaries, 'state_path', lambda state: tmp_path / f'{state}.json')
    monkeypatch.setattr(loader, 'state_path', lambda state: tmp_path / f'{state}.json')
    monkeypatch.setattr(expansion, 'CACHE', tmp_path)
    monkeypatch.setattr(expansion, 'ROOT', tmp_path)
    yield db, tmp_path
    db.close()
    engine.dispose()


def race(db, state, when, stage, party=None):
    office = Office(state_fips=state, type=OfficeType.GOVERNOR)
    r = Race(office=office, election_type=stage, election_date=when, party=party)
    r.candidates = [Candidate(name='Ann Able', party='DEM'), Candidate(name='Bob Baker', party='REP')]
    db.add(r)
    db.commit()
    return r


def write_pa(path, *, ambiguous=False):
    import csv
    rows = []
    for precinct, name in [('10', 'First X East'), ('20', 'Other' if ambiguous else 'Not a usable label')]:
        for sid, first, last, votes in [('A', 'ANN', 'ABLE', 30), ('B', 'BOB', 'BAKER', 20)]:
            row = [''] * 37
            for i, value in {0: '2026', 1: 'P', 2: '1', 3: precinct, 5: '0', 8: 'GOV', 9: 'DEM', 10: sid,
                             11: last, 12: first, 15: str(votes), 21: '4', 22: name, 28: '5', 29: '001'}.items():
                row[i] = value
            rows.append(row)
    with (path / 'pa_primary_2026.txt').open('w', newline='', encoding='utf-8') as f:
        csv.writer(f).writerows(rows)


def test_pa_uses_verified_county_mcd_identity_for_other_wards(world):
    db, path = world
    r = race(db, '42', date(2026, 5, 19), ElectionType.PRIMARY, 'DEM')
    write_pa(path)
    rows, report = expansion.pa_primary(db)
    assert len(rows) == 2 and {x['race_id'] for x in rows} == {r.id}
    assert {x['geoid'] for x in rows} == {'4200100001'}
    assert sorted(x['votes'] for x in rows) == [40, 60]
    assert all(x['total_votes'] == 100 for x in rows)
    assert not report['unmatched_municipalities']


def test_pa_conflicting_mcd_mapping_is_rejected_as_a_whole(world):
    db, path = world
    race(db, '42', date(2026, 5, 19), ElectionType.PRIMARY, 'DEM')
    write_pa(path, ambiguous=True)
    rows, report = expansion.pa_primary(db)
    assert rows == [] and report['ambiguous_mcds'] == [['42001', '5']]


def test_primary_file_cannot_populate_general_election(world):
    db, path = world
    race(db, '42', date(2026, 11, 3), ElectionType.GENERAL)
    write_pa(path)
    rows, report = expansion.pa_primary(db)
    assert not rows and report['unmatched_races']


def monroe_file(path, extra=None, total=100):
    directory = path / 'output/research/municipality_results_2026-11-17'
    directory.mkdir(parents=True)
    workbook = openpyxl.Workbook()
    s = workbook.active
    s.append(['LTED', 'PRECINCT', 'Total', 'DEM Ann Able', 'WOR Ann Able', 'REP Bob Baker', 'WI', 'OV', 'UV'])
    s.append(['45001', 'First - 1', total, 40, 10, 30, 5, 5, 10])
    if extra:
        s.append(extra)
    buffer = io.BytesIO()
    workbook.save(buffer)
    for stage in ('general', 'primary'):
        with zipfile.ZipFile(directory / f'ny_monroe_{stage}.zip', 'w') as archive:
            if stage == 'general':
                archive.writestr('Election Night/01 - Gov.xlsx', buffer.getvalue())


def test_monroe_fusion_votes_are_summed_and_blank_ballots_are_not_votes(world, monkeypatch):
    db, path = world
    race(db, '36', date(2026, 11, 3), ElectionType.GENERAL)
    monkeypatch.setattr(expansion, 'monroe_crosswalk', lambda index: {'45001': '3605500001'})
    monroe_file(path)
    rows, report = expansion.ny_monroe(db)
    assert not report['rejected'] and len(rows) == 2
    assert sorted(x['votes'] for x in rows) == [30, 50]
    assert all(x['total_votes'] == 85 for x in rows)


def test_unknown_monroe_reporting_unit_does_not_get_guessed(world, monkeypatch):
    db, path = world
    race(db, '36', date(2026, 11, 3), ElectionType.GENERAL)
    monkeypatch.setattr(expansion, 'monroe_crosswalk', lambda index: {'45001': '3605500001'})
    monroe_file(path, extra=['99999', 'Unknown', 10, 2, 1, 3, 0, 0, 4])
    rows, report = expansion.ny_monroe(db)
    assert not rows and report['rejected']


def test_impossible_vote_total_is_rejected(world, monkeypatch):
    db, path = world
    race(db, '36', date(2026, 11, 3), ElectionType.GENERAL)
    monkeypatch.setattr(expansion, 'monroe_crosswalk', lambda index: {'45001': '3605500001'})
    monroe_file(path, total=20)
    rows, report = expansion.ny_monroe(db)
    assert not rows and report['rejected']


def test_other_existing_provider_is_preserved(world):
    db, _ = world
    r = race(db, '36', date(2026, 11, 3), ElectionType.GENERAL)
    db.add(MunicipalSnapshot(race_id=r.id, candidate_id=r.candidates[0].id, municipality_geoid='3605500001',
                            votes=123, pct_reporting=1, timestamp=datetime.now(timezone.utc), source_name='Existing clerk'))
    db.commit()
    rows = [{'race_id': r.id, 'candidate_id': r.candidates[0].id, 'geoid': '3605500001', 'votes': 5,
             'source_name': 'New clerk', 'source_url': 'https://example.test'}]
    report = expansion.load_verified(db, rows, {}, True)
    assert report['existing_provider_rows_preserved'] == 1
    assert db.query(MunicipalSnapshot).one().votes == 123


def test_legal_type_and_explicit_ballot_suffix_disambiguate_towns(world):
    _, path = world
    file = path / '42.json'
    data = json.loads(file.read_bytes())
    other = dict(data['features'][0])
    other['properties'] = {**other['properties'], 'fips': '4200100003', 'name': 'First City Borough', 'kind': 'borough'}
    data['features'].append(other)
    file.write_text(json.dumps(data), encoding='utf8')
    index = expansion.MunicipalityIndex('42')
    assert index.resolve('42001', 'First Township 08A') == '4200100001'
    assert index.resolve('42001', 'First City Borough Provisional') == '4200100003'
    assert index.resolve('42001', 'First 01') is None


def test_reimport_updates_own_source_without_duplicate_rows(world):
    db, _ = world
    r = race(db, '36', date(2026, 11, 3), ElectionType.GENERAL)
    rows = [{'race_id': r.id, 'candidate_id': c.id, 'geoid': '3605500001', 'votes': value,
             'source_name': 'Verified clerk'} for c, value in zip(r.candidates, [60, 40])]
    expansion.load_verified(db, rows, {}, True)
    rows[0]['votes'], rows[1]['votes'] = 55, 45
    expansion.load_verified(db, rows, {}, True)
    saved = db.query(MunicipalSnapshot).all()
    assert len(saved) == 2 and sorted(s.votes for s in saved) == [45, 55]


def test_county_adapter_sums_fusion_lines_and_strips_explicit_party_prefix(world):
    from ingestion.municipal_county_import import candidate_columns, municipal_rows
    db, _ = world
    r = race(db, '36', date(2026, 11, 3), ElectionType.GENERAL)
    matcher = expansion.RaceMatcher(db, '36', date(2026, 11, 3))
    choices = [{'name': 'DEM Ann Able & Lieutenant One', 'party': 'DEM'},
               {'name': 'WOR Ann Able & Lieutenant One', 'party': 'WOR'},
               {'name': 'REP Bob Baker & Lieutenant Two', 'party': 'REP'},
               {'name': 'Write-in', 'write_in': True}]
    matched, columns = candidate_columns(matcher, (OfficeType.GOVERNOR, None), 'GENERAL', choices)
    assert matched.id == r.id and sorted(map(len, columns.values())) == [1, 2]
    contest = {'precincts': [('First 01', [40, 10, 30, 5])], 'totals': [40, 10, 30, 5], 'progress': 1}
    rows, report = municipal_rows(r.id, columns, contest, expansion.MunicipalityIndex('36'), '36055', 'Clerk', 'https://example.test')
    assert sorted(row['votes'] for row in rows) == [30, 50]
    assert all(row['total_votes'] == 85 for row in rows) and report['status'] == 'validated'


def test_charter_township_and_city_same_name_are_not_confused(world):
    _, path = world
    file = path / '42.json'
    data = json.loads(file.read_bytes())
    data['features'][0]['properties'].update(name='First Charter Township', kind='charter township')
    city = {**data['features'][0], 'properties': {**data['features'][0]['properties'],
            'fips': '4200100003', 'name': 'First City', 'kind': 'city'}}
    data['features'].append(city)
    file.write_text(json.dumps(data))
    index = expansion.MunicipalityIndex('42')
    assert index.resolve('42001', 'First Charter Township, Precinct 01') == '4200100001'
    assert index.resolve('42001', 'First City Precinct 01') == '4200100003'
    assert index.resolve('42001', 'First 01') is None


def test_county_adapter_rejects_unreconciled_and_unattributed_votes(world):
    from ingestion.municipal_county_import import municipal_rows
    _, _path = world
    index = expansion.MunicipalityIndex('36')
    contest = {'precincts': [('First 01', [60, 40])], 'totals': [61, 40], 'progress': 1}
    with pytest.raises(ValueError, match='reconcile'):
        municipal_rows(1, {1: [0], 2: [1]}, contest, index, '36055', 'Clerk', 'https://example.test')
    contest['precincts'].append(('Cannot be assigned', [1, 0]))
    rows, report = municipal_rows(1, {1: [0], 2: [1]}, contest, index, '36055', 'Clerk', 'https://example.test')
    assert not rows and report['status'] == 'unassigned_votes'


def test_county_office_recognition_does_not_confuse_state_and_federal_races():
    from ingestion.municipal_county_import import contest_scope
    assert contest_scope('Secretary of State') == (OfficeType.SECRETARY_OF_STATE, None)
    assert contest_scope('Member of Assembly 95th District') == (OfficeType.STATE_LEG_LOWER, '95')
    assert contest_scope('Representative in Congress 4th District') == (OfficeType.HOUSE, '4')
    assert contest_scope('State Senator 19th District') == (OfficeType.STATE_LEG_UPPER, '19')
    assert contest_scope('Senator in the General Assembly 36th District') == (OfficeType.STATE_LEG_UPPER, '36')
    assert contest_scope('County Treasurer') is None


def test_exact_candidate_name_beats_a_duplicate_with_different_middle_name(world):
    db, _ = world
    r = race(db, '36', date(2026, 11, 3), ElectionType.GENERAL)
    db.add(Candidate(race_id=r.id, name='Ann Extra Able', party='DEM'))
    db.commit()
    matcher = expansion.RaceMatcher(db, '36', date(2026, 11, 3))
    assert matcher.candidate(matcher.races[0], 'Ann Able').id == r.candidates[0].id


def test_withheld_count_excludes_entire_town_without_reconstructing_votes(world):
    from ingestion.municipal_county_import import municipal_rows
    _db, _path = world
    contest = {'precincts': [('First 01', [60, 40]), ('Other 01', [30, 70])],
               'withheld': ['First 02'], 'totals': [91, 111], 'progress': 1}
    rows, report = municipal_rows(1, {1: [0], 2: [1]}, contest, expansion.MunicipalityIndex('36'),
                                  '36055', 'Clerk', 'https://example.test')
    assert {r['geoid'] for r in rows} == {'3605500002'}
    assert sorted(r['votes'] for r in rows) == [30, 70]
    assert all(r['total_votes'] == 100 for r in rows)
    assert report['incomplete'] == ['3605500001']
    contest['withheld'] = ['Unknown area']
    rows, report = municipal_rows(1, {1: [0], 2: [1]}, contest, expansion.MunicipalityIndex('36'),
                                  '36055', 'Clerk', 'https://example.test')
    assert not rows and report['status'] == 'unassigned_withheld_unit'


def test_published_district_code_crosswalk_handles_subprecincts_only_in_its_county(world, monkeypatch):
    from ingestion import municipal_county_import as common
    _db, path = world
    monkeypatch.setattr(common, 'CACHE', path)
    (path / 'municipality_crosswalks.json').write_text(json.dumps({'36055': {
        'source_url': 'https://example.test/official-polling-locations', 'units': {'0100': '3605500001'}}}))
    index = common.CountyMunicipalities('36')
    assert index.resolve('36055', '0100-2 CV') == '3605500001'
    assert index.resolve('36055', '9999 Unknown') is None
    assert index.resolve('36001', '0100-2 CV') is None


@pytest.mark.parametrize('label', ['First ED 1', 'Town of First 1 LD 2', 'First 1st Ward'])
def test_explicit_election_district_suffixes_keep_exact_municipality_identity(world, label):
    _db, _path = world
    assert expansion.MunicipalityIndex('36').resolve('36055', label) == '3605500001'
