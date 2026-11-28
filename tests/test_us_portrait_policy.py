from datetime import date
import sqlite3

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, State
from app.services import us_portrait_policy as policy


PHOTO = '/static/images/portraits/reviewed-test.png'


def manifest():
    return {'assets': {PHOTO: {'status': 'approved', 'studio_approved': True, 'photographic': True,
                              'person': 'p', 'source': 'https://example.gov/portrait', 'rights': 'Public domain',
                              'sha256': 'a'*64, 'width': 512, 'height': 256}},
            'people': {'p': {'country': 'USA', 'rights': {'license': 'Public domain', 'author': 'Official Studio'},
                             'source': {'url': 'https://example.gov/photo.jpg', 'file_page': 'https://example.gov/portrait',
                                        'sha256': 'b'*64}}}}


def test_permission_is_tied_to_the_reviewed_portrait_source():
    m = manifest()
    assert policy.reviewed_paths(m) == {PHOTO}
    m['people']['p']['source']['file_page'] = 'https://example.gov/a-different-photo'
    assert not policy.reviewed_paths(m)


def test_approved_outdoor_photo_still_requires_the_same_reuse_evidence():
    m = manifest()
    m['assets'][PHOTO].update(studio_approved=False, portrait_approved=True, capture_setting='posed_outdoor')
    assert policy.reviewed_paths(m) == {PHOTO}
    m['people']['p']['rights']['license'] = 'unknown'
    assert not policy.reviewed_paths(m)


def test_owner_display_decision_is_source_specific_and_does_not_become_a_free_license():
    m = manifest()
    source = m['people']['p']['source']
    rights = m['people']['p']['rights']
    rights.update(license='Reuse rights unverified', status='unverified_owner_selected',
                  owner_display_decision={'explicit_user_request': True, 'recorded_at': '2026-11-26',
                                          'reason': 'Owner requested this official portrait despite unresolved rights',
                                          'source_sha256': source['sha256'], 'source_page': source['file_page']})
    m['assets'][PHOTO].update(rights=rights['license'], owner_use_approved=True)
    assert policy.reviewed_paths(m) == {PHOTO}
    assert rights['license'] not in policy.LICENSES
    for key, replacement in [('source_sha256', 'wrong'), ('source_page', 'https://elsewhere.gov/photo'),
                             ('explicit_user_request', False)]:
        original = rights['owner_display_decision'][key]
        rights['owner_display_decision'][key] = replacement
        assert not policy.reviewed_paths(m)
        rights['owner_display_decision'][key] = original
    m['assets'][PHOTO]['owner_use_approved'] = False
    assert not policy.reviewed_paths(m)


@pytest.mark.parametrize('change', ['unrecorded_license', 'no_author', 'legacy_centering', 'foreign_person', 'no_source_hash'])
def test_public_visibility_or_centering_alone_never_grants_permission(change):
    m = manifest()
    if change == 'unrecorded_license':
        m['people']['p']['rights']['license'] = 'unknown'
    elif change == 'no_author':
        m['people']['p']['rights'].pop('author')
    elif change == 'legacy_centering':
        m['assets'][PHOTO].pop('studio_approved')
        m['assets'][PHOTO]['centering_approved'] = True
    elif change == 'foreign_person':
        m['people']['p']['country'] = 'CAN'
    else:
        m['people']['p']['source'].pop('sha256')
    assert not policy.reviewed_paths(m)


@pytest.mark.parametrize('url', [None, '/static/images/candidates/123.png',
                               'https://media-cldnry.s-nbcnews.com/headshot.png',
                               'https://campaign.example/headshot.jpg'])
def test_unreviewed_image_uses_existing_person_icon(url):
    assert policy.public_photo(url, allowed=frozenset({PHOTO})) == policy.PLACEHOLDER


def test_queries_do_not_bypass_the_allowlist():
    assert policy.public_photo(PHOTO+'?v=2', allowed=frozenset({PHOTO})) == PHOTO
    assert policy.public_photo('/unreviewed.png?v='+PHOTO, allowed=frozenset({PHOTO})) == policy.PLACEHOLDER


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(policy, 'approved_paths', lambda: frozenset({PHOTO}))
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(State(fips='01', name='Alabama', abbr='AL', timezone_ids='America/Chicago'))
        session.commit()
        yield session
    engine.dispose()


def race(db, kind=OfficeType.SENATE, year=2026, *, flush=True):
    office = Office(type=kind, state_fips='01')
    r = Race(office=office, election_type=ElectionType.GENERAL, election_date=date(year, 11, 3))
    db.add(r)
    if flush:
        db.flush()
    return r


@pytest.mark.parametrize('kind', [OfficeType.SENATE, OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL, OfficeType.GOVERNOR])
def test_all_requested_offices_block_unreviewed_insert_and_update(db, kind):
    r = race(db, kind)
    c = Candidate(race_id=r.id, name='Real Candidate', party='DEM', photo_url='/unreviewed.png')
    db.add(c)
    db.commit()
    assert c.photo_url == policy.PLACEHOLDER
    c.photo_url = PHOTO
    db.commit()
    assert c.photo_url == PHOTO
    c.photo_url = '/another-unreviewed.png'
    db.commit()
    assert c.photo_url == policy.PLACEHOLDER


def test_new_unflushed_race_and_office_and_2027_are_covered(db):
    r = race(db, OfficeType.GOVERNOR, year=2027, flush=False)
    c = Candidate(race=r, name='New Candidate', party='REP', photo_url='/unreviewed.png')
    db.add(c)
    db.commit()
    assert c.photo_url == policy.PLACEHOLDER


def test_policy_does_not_change_other_offices_or_candidate_fields(db, monkeypatch):
    r = race(db, OfficeType.ATTORNEY_GENERAL)
    c = Candidate(race=r, name='Other Candidate', party='DEM', photo_url='/existing.png', incumbent=True)
    db.add(c)
    db.commit()
    assert c.photo_url == '/existing.png'
    c.party = 'IND'
    monkeypatch.setattr(policy, 'approved_paths', lambda: pytest.fail('No portrait work for a party-only flush'))
    db.commit()
    assert (c.name, c.party, c.incumbent) == ('Other Candidate', 'IND', True)


def test_nbc_photo_sync_cannot_download_an_unverified_scoped_image(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from ingestion import sync_nbc_headshots as sync
    download = Mock(side_effect=AssertionError('Unlicensed photo must not be fetched'))
    monkeypatch.setattr(sync, '_download', download)
    race = SimpleNamespace(office=SimpleNamespace(type=OfficeType.HOUSE))
    stats = {}
    sync._process_race(Mock(), race, [SimpleNamespace(headshot_url='https://news.example/photo.png')], False, stats, False)
    assert stats['blocked_unlicensed_photo_import'] == 1
    download.assert_not_called()


def test_raw_maintenance_and_rollback_paths_follow_the_same_scope_rule():
    with sqlite3.connect(':memory:') as con:
        con.executescript('''
            create table offices(id integer, type text);
            create table races(id integer, office_id integer);
            create table candidates(id integer, race_id integer);
            insert into offices values(1,'HOUSE'),(2,'ATTORNEY_GENERAL');
            insert into races values(1,1),(2,2);
            insert into candidates values(1,1),(2,2);
        ''')
        allowed = frozenset({PHOTO})
        assert policy.sqlite_public_photo(con, 1, '/old-feed.png', allowed=allowed) == policy.PLACEHOLDER
        assert policy.sqlite_public_photo(con, 1, PHOTO, allowed=allowed) == PHOTO
        assert policy.sqlite_public_photo(con, 2, '/existing.png', allowed=allowed) == '/existing.png'
        with pytest.raises(ValueError, match='Unknown candidate'):
            policy.sqlite_public_photo(con, 999, PHOTO, allowed=allowed)
