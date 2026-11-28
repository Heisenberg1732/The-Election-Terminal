"""Move unused, unverified scoped portrait files outside the public static tree.

Reversible file quarantine only. Any portrait still referenced by another
candidate or an app JSON/template/script remains untouched and is reported.
"""
import argparse
import hashlib
import os
import re
import shutil
import sqlite3

from ingestion import portrait_manifest as pm
from ingestion.us_public_portraits import DB, ROOT, WORK
from ingestion.us_studio_portraits import read, write
from ingestion.portrait_tool import write_credits


def candidates(manifest):
    pending = {r['old'] for run in read(WORK/'publication.json', []) for r in run['changes']
               if (r.get('old') or '').startswith('/static/images/')}
    result = set()
    while pending:
        url = pending.pop()
        asset = manifest['assets'].get(url, {})
        if url in result or asset.get('studio_approved') or asset.get('portrait_approved') or url.endswith('/placeholder.svg'):
            continue
        result.add(url)
        parent = asset.get('centering', {}).get('parent')
        if parent and parent.startswith('/static/images/'):
            pending.add(parent)
    return result


def public_references(urls):
    with sqlite3.connect(f'file:{DB}?mode=ro', uri=True, timeout=60) as con:
        referenced = {r[0].split('?', 1)[0] for r in con.execute('select photo_url from candidates where photo_url is not null')}
    protected = {url: ['current candidate'] for url in urls & referenced}
    pattern = re.compile(rb'/static/images/[^\s"\x27<>\\?#]+')
    for file in (ROOT/'app').rglob('*'):
        if not file.is_file() or file.suffix not in {'.json', '.js', '.html', '.css'}:
            continue
        tail = b''
        with file.open('rb') as stream:
            while chunk := stream.read(512*1024):
                data = tail + chunk.replace(b'\\/', b'/')
                for match in pattern.finditer(data):
                    url = match[0].decode('utf-8', errors='replace')
                    if url in urls:
                        protected.setdefault(url, []).append(str(file.relative_to(ROOT)))
                tail = data[-1024:]
    return {url: sorted(set(refs)) for url, refs in protected.items()}


def run(apply=False):
    manifest = pm.load()
    urls = candidates(manifest)
    protected = public_references(urls)
    proposed = []
    image_root = (pm.STATIC/'images').resolve()
    archive_root = (WORK/'quarantine').resolve()
    assert archive_root.is_relative_to(ROOT.resolve()) and not archive_root.is_relative_to(pm.STATIC.resolve())
    for url in sorted(urls - protected.keys()):
        source = (pm.STATIC/url.removeprefix('/static/')).resolve()
        target = (archive_root/url.removeprefix('/static/')).resolve()
        if (not source.is_relative_to(image_root) or not target.is_relative_to(archive_root)
                or not source.is_file() or source.suffix.lower() not in {'.png', '.jpg', '.jpeg', '.webp'}):
            continue
        proposed.append({'url': url, 'source': str(source.relative_to(ROOT)),
                         'archive': str(target.relative_to(ROOT)), 'sha256': hashlib.sha256(source.read_bytes()).hexdigest()})
    write(WORK/'quarantine_plan.json', {'files': proposed, 'protected_references': protected})
    if not apply:
        print({'unused_unverified_files': len(proposed), 'protected_files': len(protected)}, flush=True)
        return
    journal_path = WORK/'quarantine_publication.json'
    previous = read(journal_path, {})
    if not proposed:
        if not journal_path.exists():
            write(journal_path, {'at': pm.now_iso(), 'files': [], 'protected_references': protected,
                                 'copyright_infringement_claim': False})
        print({'quarantined_outside_public_tree': 0, 'protected_files': len(protected)}, flush=True)
        return
    before_hash = pm.sha256_of(pm.MANIFEST_PATH)
    stamp = pm.now_iso().replace(':', '-')
    backup = WORK/'backups'/('quarantine-'+stamp)
    backup.mkdir(parents=True)
    shutil.copyfile(pm.MANIFEST_PATH, backup/'portrait_manifest.json')
    moved = []
    try:
        assert pm.sha256_of(pm.MANIFEST_PATH) == before_hash
        for row in proposed:
            source, target = ROOT/row['source'], ROOT/row['archive']
            assert hashlib.sha256(source.read_bytes()).hexdigest() == row['sha256']
            target.parent.mkdir(parents=True, exist_ok=True)
            assert not target.exists(), 'Archive already exists; review rather than overwrite'
            os.replace(source, target)
            moved.append(row)
            if row['url'] in manifest['assets']:
                asset = manifest['assets'][row['url']]
                asset.update(status_before_quarantine=asset.get('status'), status='quarantined_unverified_source',
                             private_archive=row['archive'], quarantine_reason='Unused scoped image without verified public-use indoor source')
        retired = {r['url'] for r in moved}
        for person in manifest.get('people', {}).values():
            url = person.get('canonical')
            if url in retired:
                person['quarantined_portrait'] = {
                    'former_canonical': url, 'private_archive': manifest['assets'][url]['private_archive'],
                    'reason': 'Unverified public-use source; private evidence retained for later review'}
                person['canonical'] = None
        manifest['upgrades'] = {old: new for old, new in manifest.get('upgrades', {}).items() if new not in retired}
        pm.save(manifest)
        write_credits()
    except BaseException:
        for row in reversed(moved):
            os.replace(ROOT/row['archive'], ROOT/row['source'])
        shutil.copyfile(backup/'portrait_manifest.json', pm.MANIFEST_PATH)
        write_credits()
        raise
    write(journal_path, {'at': pm.now_iso(), 'files': previous.get('files', []) + moved,
                        'protected_references': protected,
                        'runs': previous.get('runs', []) + [{'backup': str(backup.relative_to(ROOT)), 'files_moved': len(moved)}],
                        'backup': str(backup.relative_to(ROOT)), 'copyright_infringement_claim': False})
    print({'quarantined_outside_public_tree': len(moved), 'protected_files': len(protected)}, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    run(parser.parse_args().apply)
