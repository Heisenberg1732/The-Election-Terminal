import hashlib
import json
import sqlite3

import pytest

from ingestion import us_portrait_quarantine as q


def setup(tmp_path, monkeypatch, *, protected=False):
    static = tmp_path/'app/static'
    static.mkdir(parents=True)
    work = tmp_path/'data/us_public_portraits'
    work.mkdir(parents=True)
    db = tmp_path/'data/election.db'
    with sqlite3.connect(db) as con:
        con.execute('create table candidates(photo_url text)')
        if protected:
            con.execute('insert into candidates values (?)', ('/static/images/old.png',))
    source = static/'images/old.png'
    source.parent.mkdir()
    source.write_bytes(b'original portrait bytes')
    (work/'publication.json').write_text(json.dumps([{'changes': [{'old': '/static/images/old.png'}]}]))
    manifest_path = tmp_path/'manifest.json'
    manifest = {'assets': {'/static/images/old.png': {'status': 'legacy_approved'}}, 'upgrades': {},
                'people': {'legacy': {'canonical': '/static/images/old.png'}}}
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setattr(q, 'ROOT', tmp_path)
    monkeypatch.setattr(q, 'WORK', work)
    monkeypatch.setattr(q, 'DB', db)
    monkeypatch.setattr(q.pm, 'STATIC', static)
    monkeypatch.setattr(q.pm, 'MANIFEST_PATH', manifest_path)
    monkeypatch.setattr(q.pm, 'load', lambda: json.loads(manifest_path.read_text()))
    monkeypatch.setattr(q.pm, 'save', lambda data: manifest_path.write_text(json.dumps(data)))
    monkeypatch.setattr(q, 'write_credits', lambda: None)
    return source, work, manifest_path


def test_only_unused_images_move_and_original_bytes_remain_recoverable(tmp_path, monkeypatch):
    source, work, path = setup(tmp_path, monkeypatch)
    original = source.read_bytes()
    q.run(apply=True)
    archived = work/'quarantine/images/old.png'
    assert not source.exists() and archived.read_bytes() == original
    assert json.loads(path.read_text())['assets']['/static/images/old.png']['status'] == 'quarantined_unverified_source'
    person = json.loads(path.read_text())['people']['legacy']
    assert person['canonical'] is None
    assert person['quarantined_portrait']['former_canonical'] == '/static/images/old.png'
    report = json.loads((work/'quarantine_publication.json').read_text())
    assert report['files'][0]['sha256'] == hashlib.sha256(original).hexdigest()
    q.run(apply=True)
    assert len(json.loads((work/'quarantine_publication.json').read_text())['files']) == 1
    assert archived.read_bytes() == original


def test_another_candidate_or_an_app_data_reference_protects_the_file(tmp_path, monkeypatch):
    source, work, path = setup(tmp_path, monkeypatch, protected=True)
    q.run(apply=True)
    assert source.exists()
    assert not json.loads((work/'quarantine_publication.json').read_text())['files']
    with sqlite3.connect(q.DB) as con:
        con.execute('delete from candidates')
    data = tmp_path/'app/static/data'
    data.mkdir()
    (data/'other-election.json').write_text('{"photo":"/static/images/old.png"}')
    assert '/static/images/old.png' in q.public_references({'/static/images/old.png'})


def test_reviewed_outdoor_portrait_is_not_archived_even_if_no_longer_referenced(tmp_path, monkeypatch):
    source, work, path = setup(tmp_path, monkeypatch)
    manifest = json.loads(path.read_text())
    manifest['assets']['/static/images/old.png'].update(studio_approved=False, portrait_approved=True)
    path.write_text(json.dumps(manifest))
    q.run(apply=True)
    assert source.exists()
    assert not json.loads((work/'quarantine_publication.json').read_text())['files']


def test_manifest_failure_restores_moved_files_and_original_manifest(tmp_path, monkeypatch):
    source, work, path = setup(tmp_path, monkeypatch)
    original = path.read_bytes()
    def fail(_):
        raise OSError('test publication failure')
    monkeypatch.setattr(q.pm, 'save', fail)
    with pytest.raises(OSError, match='test publication failure'):
        q.run(apply=True)
    assert source.read_bytes() == b'original portrait bytes'
    assert path.read_bytes() == original
    assert not (work/'quarantine/images/old.png').exists()
