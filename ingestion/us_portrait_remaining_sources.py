"""Batch public portrait metadata research; no automatic identity/rights approval.

Searches every remaining photographed U.S. candidate, including candidates whose
old feed origin cannot be established. File-name hits are leads only. Candidate
identity, actual pose, source rights and photographic date need separate review.
"""
from __future__ import annotations

from ingestion import us_studio_portraits as u, portrait_sources as p
from ingestion.us_portrait_review import WORK


def main():
    inventory=u.read(WORK/'inventory.json')
    names=sorted({u.clean_name(r['name']) for a in inventory if not a['verified_studio'] for r in a['rows'] if len(u.tokens(u.clean_name(r['name'])))>=2})
    output=u.read(WORK/'remaining_commons_batches.json',[])
    done={n for b in output if b.get('status')=='researched' and b.get('query_version')==3 for n in b['names']}
    names=[n for n in names if n not in done]
    for start in range(0,len(names),12):
        part=names[start:start+12]
        # Wikimedia's backend here supports plain quoted-name OR, but returns
        # no results for parenthesized alternatives or global intitle filters.
        # Retain truncation evidence rather than calling a partial list complete.
        query=' OR '.join('"'+n.replace('"','')+'"' for n in part)
        record={'names':part,'query':query,'query_version':3}
        try:
            body=p._get_json(p.COMMONS,{'action':'query','generator':'search','gsrsearch':query,'gsrnamespace':6,'gsrlimit':100,'prop':'imageinfo','iiprop':'url|size|mime|sha1|extmetadata'})
            files=[]
            for page in body.get('query',{}).get('pages',[]):
                info=(page.get('imageinfo') or [{}])[0];meta=info.get('extmetadata',{})
                field=lambda key:p._strip(meta.get(key,{}).get('value'))
                files.append({'title':page['title'],'url':info.get('url'),'width':info.get('width'),'height':info.get('height'),'mime':info.get('mime'),'sha1':info.get('sha1'),
                              'file_page':info.get('descriptionurl'),'author':field('Artist'),'license':field('LicenseShortName'),'license_url':field('LicenseUrl'),
                              'date':field('DateTimeOriginal'),'description':field('ImageDescription'),'attribution_required':field('AttributionRequired')=='true'})
            record.update(status='researched',files=files,truncated=bool(body.get('continue')))
        except Exception as exc:
            record.update(status='source_error',error=str(exc)[:200])
        output.append(record);u.write(WORK/'remaining_commons_batches.json',output)
        print({'batches':len(output),'names_this_run':min(start+12,len(names)),'remaining_names_this_run':max(0,len(names)-start-12)},flush=True)
        if record['status']=='source_error':break


if __name__=='__main__':main()
