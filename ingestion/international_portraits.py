"""Reviewed international portrait replacements, using the existing photo pipeline.

No faces are generated or relit. Source metadata is verified before staging;
publication requires the exact visually reviewed derivative hash. Runtime
rendering does no image processing or network discovery.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import re
import time
import unicodedata
import requests

from ingestion import portrait_manifest as pm, portrait_pipeline as pp, portrait_sources as ps
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / 'ingestion/international_portrait_sources.json'
WORK = ROOT / 'output/international_portrait_review'


def require_country_review(row):
    """A same-name foreign politician is not an identity match.

    Wikidata citizenship can be incomplete or contested; a written manual
    identity review may instead document the verified office/source match.
    """
    if row.get('expectedCountryItem') not in row.get('verifiedCitizenships',[]):
        if len(row.get('reviewedCountryEvidence','').strip())<60:
            raise ValueError('Country/identity review required: '+row['qid'])


def discover():
    """Research leads only; none of these files are automatically approved."""
    policy=json.loads((ROOT/'ingestion/international_portrait_review.json').read_text(encoding='utf-8'))
    target=WORK/'discovery.json'
    records=json.loads(target.read_text(encoding='utf-8')) if target.exists() else {}
    for row in policy['replacementQueue']:
        names=[n for n in row.get('nameLeads',[]) if '&' not in n]
        if not names:
            continue
        name=names[0]
        if name in records:
            continue
        try:
            records[name]={'paths':[row['path']],'leads':ps.search_people(name,limit=3)}
        except ps.SourceError as exc:
            records[name]={'error':str(exc)}
        atomic_write_json(target,records)
        print('researched',name,flush=True)
    fold=lambda n:re.sub(r'[^a-z0-9]','',unicodedata.normalize('NFKD',n).encode('ascii','ignore').decode().lower())
    chosen={}
    for name,record in records.items():
        hits=[h for h in record.get('leads',[]) if fold(h.get('label') or '')==fold(name)
              and re.search('politic|minister|president|member|parliament|governor|leader|mayor|senator',h.get('description') or '',re.I)]
        if len(hits)==1:
            chosen[name]=hits[0]['qid']
    files=ps.p18_files(chosen.values())
    titles=list(dict.fromkeys(t for fs in files.values() for t in fs))
    metadata=ps.commons_info(titles)
    thumbs={}
    for start in range(0,len(titles),50):
        body=ps._get_json(ps.COMMONS,{'action':'query','titles':'|'.join(titles[start:start+50]),'prop':'imageinfo','iiprop':'url','iiurlwidth':400})
        for item in body.get('query',{}).get('pages',[]):
            info=(item.get('imageinfo') or [{}])[0]
            thumbs[item['title']]=info.get('thumburl') or info.get('url')
    (WORK/'discovered').mkdir(exist_ok=True)
    candidates=[]
    cooldowns={}
    for name,qid in chosen.items():
        for i,title in enumerate(files.get(qid,[])):
            info=metadata.get(title)
            if not info or not ps.score(info)['acceptable'] or not thumbs.get(title):
                continue
            destination=WORK/'discovered'/f'{qid}_{i}.jpg'
            record={'name':name,'qid':qid,'metadata':info,'path':destination.relative_to(ROOT).as_posix()}
            if not destination.exists():
                try:
                    from urllib.parse import urlsplit
                    host=urlsplit(thumbs[title]).hostname
                    if cooldowns.get(host,0)>time.monotonic():
                        record['error']='source_cooldown';candidates.append(record)
                        continue
                    response=requests.get(thumbs[title],headers={'User-Agent':ps.USER_AGENT},timeout=(5,12))
                    if response.status_code==429:
                        record['error']='rate_limited';candidates.append(record)
                        retry=response.headers.get('Retry-After','')
                        cooldowns[host]=time.monotonic()+(max(60,int(retry)) if retry.isdigit() else 60)
                        atomic_write_json(WORK/'discovered_sources.json',candidates)
                        continue  # Respect the host's cooldown; other sources can still work.
                    response.raise_for_status()
                    if len(response.content)>15_000_000:
                        raise ValueError('Source image oversized')
                    destination.write_bytes(response.content)
                except (requests.RequestException,ValueError) as exc:
                    record['error']=str(exc)[:160]
                time.sleep(1)
            candidates.append(record)
            atomic_write_json(WORK/'discovered_sources.json',candidates)
            print('downloaded lead',name,title,flush=True)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare():
    policy=json.loads(POLICY.read_text(encoding='utf-8'))
    titles=[row['file'] for row in policy['portraits']]
    metadata=ps.commons_info(titles)
    (WORK/'prepared').mkdir(parents=True,exist_ok=True)
    segmenter=pp.Segmenter()
    previous_path=WORK/'prepared.json'
    previous={r['qid']:r for r in json.loads(previous_path.read_text(encoding='utf-8'))} if previous_path.exists() else {}
    reports=[]
    for row in policy['portraits']:
        require_country_review(row)
        info=metadata.get(row['file'])
        if not info:
            raise ValueError('Source metadata unavailable: '+row['file'])
        approval=ps.accept(info,qid=row['qid'],identity_evidence=row['evidence'])
        source=WORK/'sources'/f"{row['qid']}.jpg"
        if not source.exists():
            raise ValueError('Download and visually review source first: '+str(source))
        # A source may be a documented Commons thumbnail. Bind it to this exact
        # reviewed source so replacing a cache file cannot publish unseen pixels.
        if digest(source)!=row['sourceSha256']:
            raise ValueError('Reviewed source changed: '+row['qid'])
        override=tuple(row['crop']) if row.get('crop') else None
        exclusions=row.get('reviewedAlphaExclusions',[])
        polygons=row.get('reviewedAlphaPolygons',[])
        recipe=pp.recipe_key(row['sourceSha256'],override,segmenter.model)
        if exclusions or polygons:
            recipe=hashlib.sha256((recipe+json.dumps([exclusions,polygons],sort_keys=True)).encode()).hexdigest()
        prior=previous.get(row['qid'],{})
        output=WORK/'prepared'/f"{row['qid']}.png"
        if prior.get('recipe_key')==recipe and output.exists() and digest(output)==prior.get('sha256'):
            reports.append(prior)
            continue
        result=pp.process(source.read_bytes(),segmenter=segmenter,override=override,stage=WORK/'prepared',name=row['qid'])
        if (exclusions or polygons) and result.image is not None:
            # Explicitly reviewed background remnants only: alter alpha,
            # never synthesize or repaint any part of the person's face.
            from PIL import ImageDraw
            box=result.metrics['subject_box'];x0,y0,x1,y1=box
            scale=min(pp.CANVAS[1]*pp.HEAD_FRACTION/(y1-y0),pp.CANVAS[0]*.9/(x1-x0))
            w,h=round((x1-x0)*scale),round((y1-y0)*scale)
            left,top=(pp.CANVAS[0]-w)//2,pp.CANVAS[1]-h
            alpha=result.image.getchannel('A');draw=ImageDraw.Draw(alpha)
            for rect in exclusions:
                if len(rect)!=4 or rect[2]<=rect[0] or rect[3]<=rect[1]:
                    raise ValueError('Invalid reviewed alpha exclusion')
                draw.rectangle((round(left+(rect[0]-x0)*scale),round(top+(rect[1]-y0)*scale),
                                round(left+(rect[2]-x0)*scale),round(top+(rect[3]-y0)*scale)),fill=0)
            for polygon in polygons:
                if len(polygon)<3 or any(len(point)!=2 for point in polygon):
                    raise ValueError('Invalid reviewed alpha polygon')
                draw.polygon([(round(left+(x-x0)*scale),round(top+(y-y0)*scale)) for x,y in polygon],fill=0)
            result.image.putalpha(alpha)
            result.image.save(output,format='PNG',optimize=True)
            pp.contact_sheet(result.image).save(WORK/'prepared'/f"{row['qid']}_preview.png")
            result.metrics['reviewed_alpha_exclusions']=exclusions
            result.metrics['reviewed_alpha_polygons']=polygons
        report={'qid':row['qid'],'names':row['names'],'country':row['country'],
                'verdict':result.verdict,'issues':result.issues,'metrics':result.metrics,
                'approval':approval,'recipe_key':recipe,'source_sha256':result.source_sha256}
        if result.image is not None:
            path=WORK/'prepared'/f"{row['qid']}.png"
            report['sha256']=digest(path)
        reports.append(report)
        print(row['names'][0],result.verdict,result.issues,flush=True)
    atomic_write_json(WORK/'prepared.json',reports)


def publish():
    policy=json.loads(POLICY.read_text(encoding='utf-8'))
    prepared={r['qid']:r for r in json.loads((WORK/'prepared.json').read_text(encoding='utf-8'))}
    manifest=pm.load()
    for row in policy['portraits']:
        report=prepared.get(row['qid'],{})
        path=WORK/'prepared'/f"{row['qid']}.png"
        if not row.get('approvedDerivativeSha256'):
            continue
        require_country_review(row)
        if report.get('approval',{}).get('source',{}).get('title')!=row['file']:
            raise ValueError('Reviewed source metadata changed: '+row['qid'])
        if report.get('verdict')!='ok' or digest(path)!=row['approvedDerivativeSha256'] or report.get('sha256')!=digest(path):
            raise ValueError('Derivative is unreviewed or changed: '+row['qid'])
        if digest(WORK/'sources'/f"{row['qid']}.jpg")!=row['sourceSha256'] or report['source_sha256']!=row['sourceSha256']:
            raise ValueError('Source changed after preparation: '+row['qid'])
        # A new path also invalidates caches and keeps the previous canonical
        # portrait intact for rollback.
        filename=f"{row['qid']}-studio-{digest(path)[:12]}.png"
        final=pm.STATIC/'images/portraits'/filename
        shutil.copyfile(path,final)
        static_path='/static/images/portraits/'+filename
        approval=report['approval']
        source={**approval['source'],'download_sha256':row['sourceSha256'],
                'download_note':'Reviewed original or Commons rendition; hash binds the exact downloaded pixels.'}
        if manifest['people'].get(row['qid'],{}).get('canonical')==static_path:
            manifest['people'][row['qid']].update(source=source,rights=approval['rights'])
        else:
            pm.publish(manifest,pid=row['qid'],qid=row['qid'],names=row['names'],evidence=row['evidence'],
            source=source,rights=approval['rights'],
            static_path=static_path,derivative=final,
            recipe={'version':pp.RECIPE_VERSION,'model':'u2net_human_seg','key':report['recipe_key']},quality=report['metrics'])
        manifest['people'][row['qid']]['country']=row['country']
        for previous in row.get('previousPaths',[]):
            manifest.setdefault('upgrades',{})[previous]=static_path
        print('published',row['names'][0],static_path,flush=True)
    pm.save(manifest)
    from ingestion.portrait_tool import write_credits
    write_credits()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['discover','prepare','publish'])
    args=parser.parse_args()
    {'discover':discover,'prepare':prepare,'publish':publish}[args.command]()
