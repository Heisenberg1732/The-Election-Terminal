"""Extend cached source research to every name in the public-portrait scope.

Results are leads, never automatic portrait or identity approvals. Batches keep
their continuation/truncation flags. Rate limits defer work without claiming
that a portrait does not exist.
"""
import time
import requests

from ingestion import portrait_sources as ps, us_studio_portraits as u
from ingestion.us_public_portraits import WORK
from app.services.us_portrait_policy import OFFICES


def main():
    prior = u.read(u.WORK / 'remaining_review/remaining_commons_batches.json', [])
    output = u.read(WORK / 'source_research_batches.json', [])
    known = {n for b in prior + output if b.get('status') == 'researched' for n in b['names']}
    rows = [r for r in u.candidate_rows() if r['office'] in OFFICES]
    names = sorted({u.clean_name(r['name']) for r in rows if len(u.tokens(u.clean_name(r['name']))) >= 2
                    and not u.pm.is_verified_studio_photo(r['photo_url'])})
    pending = [n for n in names if n not in known]
    session = requests.Session()
    session.headers['User-Agent'] = ps.USER_AGENT
    for start in range(0, len(pending), 8):
        part = pending[start:start+8]
        record = {'names': part, 'query_version': 3}
        try:
            response = session.get(ps.COMMONS, params={
                'action': 'query', 'format': 'json', 'formatversion': 2, 'maxlag': 5,
                'generator': 'search', 'gsrsearch': ' OR '.join('"'+n.replace('"', '')+'"' for n in part),
                'gsrnamespace': 6, 'gsrlimit': 100, 'prop': 'imageinfo',
                'iiprop': 'url|size|mime|sha1|extmetadata'}, timeout=45)
            if response.status_code == 429:
                # A short, explicit cooldown may be retried once. Longer or
                # repeated limits defer the search rather than hammering it.
                hint = response.headers.get('Retry-After', '')
                if hint.isdigit() and int(hint) <= 60:
                    time.sleep(int(hint) + 1)
                    response = session.get(response.url, timeout=45)
            if response.status_code == 429:
                record.update(status='deferred_rate_limit', retry_after=response.headers.get('Retry-After'))
                output.append(record)
                u.write(WORK / 'source_research_batches.json', output)
                print('Source requested a cooldown; deferred remaining searches.', flush=True)
                break
            response.raise_for_status()
            body = response.json()
            if body.get('error'):
                raise ValueError(body['error'].get('code', 'metadata error'))
            files = []
            for page in body.get('query', {}).get('pages', []):
                info = (page.get('imageinfo') or [{}])[0]
                meta = info.get('extmetadata', {})
                field = lambda key: ps._strip(meta.get(key, {}).get('value'))
                files.append({'title': page['title'], 'url': info.get('url'), 'width': info.get('width'),
                              'height': info.get('height'), 'mime': info.get('mime'), 'sha1': info.get('sha1'),
                              'file_page': info.get('descriptionurl'), 'author': field('Artist'),
                              'license': field('LicenseShortName'), 'license_url': field('LicenseUrl'),
                              'date': field('DateTimeOriginal'), 'description': field('ImageDescription'),
                              'attribution_required': field('AttributionRequired') == 'true'})
            record.update(status='researched', files=files, truncated=bool(body.get('continue')))
        except (requests.RequestException, ValueError) as exc:
            record.update(status='source_error', error=type(exc).__name__)
            output.append(record)
            u.write(WORK / 'source_research_batches.json', output)
            break
        output.append(record)
        u.write(WORK / 'source_research_batches.json', output)
        print(f'Researched {min(start+8,len(pending))}/{len(pending)} additional names; {len(files)} metadata leads', flush=True)
        time.sleep(2.5)
    known = {n for b in prior + output if b.get('status') == 'researched' for n in b['names']}
    u.write(WORK / 'name_search_coverage.json', {
        'scope_names_requiring_alternative': len(names),
        'names_with_a_cached_source_search': len(set(names) & known),
        'deferred_names': [n for n in names if n not in known],
        'searches_are_not_exhaustive': True,
        'note': 'A name hit does not establish identity, indoor pose, date, or reuse permission. Partial batches remain partial.'})


if __name__ == '__main__':
    main()
