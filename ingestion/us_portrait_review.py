"""Read-only provenance and framing review of current U.S. candidate portraits.

An old candidate filename is not proof of NBC provenance. Confirmation requires
an exact file or decoded-pixel match to a photograph in NBC's public feed.
This module stages research only; it never changes candidates or live assets.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import sqlite3
import shutil
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image, ImageDraw, ImageOps, PngImagePlugin
import requests

from ingestion import us_studio_portraits as u

WORK = u.WORK / "remaining_review"


def pixel_hash(image: Image.Image) -> str:
    image = ImageOps.exif_transpose(image).convert("RGBA")
    return hashlib.sha256(str(image.size).encode() + image.tobytes()).hexdigest()


def nbc_image_url(url: str) -> bool:
    parsed = urlparse(url)
    return (parsed.scheme == "https" and parsed.hostname == "media-cldnry.s-nbcnews.com"
            and "/firecracker/headshots/" in parsed.path and "fallback" not in parsed.path.lower())


def inventory() -> list[dict]:
    registry = u.pm.load()
    groups = {}
    for row in u.candidate_rows():
        url = row.get("photo_url")
        if not url:
            continue
        group = groups.setdefault(url, {"url": url, "rows": [], "verified_studio": u.pm.is_verified_studio_photo(url, registry)})
        group["rows"].append(row)
    for url, group in groups.items():
        if url.startswith("/static/"):
            path = u.STATIC / url.split("?", 1)[0].removeprefix("/static/")
            if path.is_file() and path.suffix.lower() != ".svg":
                try:
                    with Image.open(path) as image:
                        group.update(sha256=u.sha(path), pixel_sha256=pixel_hash(image), size=list(image.size), mode=image.mode)
                except (OSError, ValueError):
                    group["problem"] = "not a readable raster image"
            else:
                group["problem"] = "placeholder or missing local asset"
        else:
            group["remote"] = True
    result = list(groups.values())
    u.write(WORK / "inventory.json", result)
    return result


def feeds() -> None:
    from app.models.election import ElectionType, OfficeType
    from app.services import nbc_client
    rows = u.candidate_rows()
    with sqlite3.connect(f"file:{u.DB}?mode=ro", uri=True) as db:
        state_names = dict(db.execute("select abbr,name from states"))
    jobs = {}
    for row in rows:
        if not row.get("photo_url") or u.pm.is_verified_studio_photo(row["photo_url"]):
            continue
        try:
            office = OfficeType(row["office"])
        except ValueError:
            continue
        url = nbc_client.race_url(state_names[row["state"]], office, ElectionType.PRIMARY)
        if url:
            jobs[url] = {"url": url, "state": row["state"], "office": row["office"]}

    def fetch(job):
        cache = WORK / "feeds" / (hashlib.sha256(job["url"].encode()).hexdigest()[:20] + ".json")
        if cache.exists():
            return u.read(cache)
        result = dict(job)
        try:
            response = requests.get(job["url"], timeout=18, headers=nbc_client.HEADERS)
            result["status"] = response.status_code
            if response.status_code == 200:
                data = response.json()
                calls = nbc_client.extract_all_house_calls(data) if job["office"] == "HOUSE" else nbc_client.extract_all_calls(data)
                result["photos"] = [{"name": c.name, "first_name": c.first_name, "last_name": c.last_name, "party": c.party,
                                     "image_url": c.headshot_url} for c in calls if c.headshot_url and nbc_image_url(c.headshot_url)]
        except (requests.RequestException, ValueError) as exc:
            result["error"] = type(exc).__name__
        u.write(cache, result)
        return result

    results = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(fetch, jobs.values()):
            results.append(result)
            if len(results) % 25 == 0:
                print(f"Reviewed {len(results)}/{len(jobs)} public feed pages", flush=True)
    u.write(WORK / "feeds.json", results)
    print({"pages": len(results), "photos": sum(len(x.get('photos', [])) for x in results)}, flush=True)


def provenance() -> None:
    assets = u.read(WORK / "inventory.json") or inventory()
    by_file, by_pixels = defaultdict(list), defaultdict(list)
    surnames = set()
    for asset in assets:
        if not asset["verified_studio"]:
            if asset.get("sha256"):
                by_file[asset["sha256"]].append(asset)
                by_pixels[asset["pixel_sha256"]].append(asset)
            for row in asset["rows"]:
                words = u.tokens(u.clean_name(row["name"]))
                if words:
                    surnames.add((row["state"], words[-1]))
    jobs = {}
    for feed in u.read(WORK / "feeds.json", []):
        for photo in feed.get("photos", []):
            words = u.tokens(photo["last_name"] or photo["name"])
            if words and (feed["state"], words[-1]) in surnames:
                jobs.setdefault(photo["image_url"], {**photo, "state": feed["state"], "feed_url": feed["url"]})

    def fetch(job):
        url = job["image_url"]
        cache = WORK / "nbc_hashes" / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".json")
        if cache.exists():
            return u.read(cache)
        result = dict(job)
        try:
            res = requests.get(url, timeout=15, headers={"User-Agent": "ElectionTerminal portrait provenance review"})
            result["status"] = res.status_code
            if res.status_code == 200:
                with Image.open(io.BytesIO(res.content)) as image:
                    result.update(sha256=hashlib.sha256(res.content).hexdigest(), pixel_sha256=pixel_hash(image))
        except (requests.RequestException, OSError, ValueError) as exc:
            result["error"] = type(exc).__name__
        u.write(cache, result)
        return result

    confirmed, responses = {}, []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for result in pool.map(fetch, jobs.values()):
            responses.append(result)
            for match_type, index, key in [("exact_file_hash", by_file, "sha256"), ("exact_decoded_pixels", by_pixels, "pixel_sha256")]:
                for asset in index.get(result.get(key), []):
                    confirmed.setdefault(asset["url"], {**asset, "provenance": []})["provenance"].append({**result, "match": match_type})
            if len(responses) % 100 == 0:
                u.write(WORK / "confirmed_nbc.json", list(confirmed.values()))
                print(f"Compared {len(responses)}/{len(jobs)} photos; {len(confirmed)} local paths confirmed", flush=True)
    u.write(WORK / "nbc_responses.json", responses)
    u.write(WORK / "confirmed_nbc.json", list(confirmed.values()))
    u.write(WORK / "unconfirmed_origin.json", [a for a in assets if not a["verified_studio"] and a["url"] not in confirmed])
    print({"confirmed_paths": len(confirmed), "candidate_entries": sum(len(a['rows']) for a in confirmed.values()), "checked_feed_photos": len(responses)}, flush=True)


def centering(*, full_head: bool = True) -> None:
    import cv2
    import numpy as np
    u.lower_priority()
    path = u.WORK / "face_detection_yunet_2023mar.onnx"
    assert u.sha(path) == "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
    detector = cv2.FaceDetectorYN.create(str(path), "", (600,600), .85,.3,5000)
    result = []
    for asset in u.read(WORK / "inventory.json") or inventory():
        record = {"url": asset['url'], "candidate_ids": [r['id'] for r in asset['rows']], "names": sorted({r['name'] for r in asset['rows']}), "verified_studio": asset['verified_studio'], "sha256": asset.get('sha256')}
        if not asset.get('sha256'):
            record['status'] = 'not_local_raster'
        else:
            image = Image.open(u.STATIC / asset['url'].split('?')[0].removeprefix('/static/')).convert('RGBA')
            # Match the actual circular presentation; hidden transparent RGB
            # outside the subject must never be treated as a second face.
            square_left=max(0,(image.width-image.height)//2) if image.width==image.height*2 else 0
            window=image.crop((square_left,0,image.width-square_left,image.height))
            rgb=Image.new('RGB',window.size,(135,145,155));rgb.paste(window,(0,0),window)
            scale=min(3,720/rgb.height);small=rgb.resize((round(rgb.width*scale),round(rgb.height*scale)))
            detector.setInputSize(small.size)
            _,faces=detector.detect(cv2.cvtColor(np.asarray(small),cv2.COLOR_RGB2BGR))
            faces=[] if faces is None else [f for f in faces if f[2]>small.width*.14 and f[3]>small.height*.17]
            if len(faces)!=1:
                record['status']='face_position_review_required'
            else:
                f=faces[0];landmarks=f[4:14].reshape(5,2)/scale;landmarks[:,0]+=square_left
                face_box=[float(v)/scale for v in f[:4]]
                face_box[0] += square_left
                center=(u.head_center_x(image, tuple(face_box)) if full_head else
                        float((landmarks[0,0]+landmarks[1,0])/2))
                if center is None:
                    record['status']='head_position_review_required'
                    result.append(record)
                    continue
                shift=round(image.width/2-center)
                record.update(status='already_centered' if abs(shift)<=2 else 'centering_review_required', face_box=face_box, face_landmarks=landmarks.tolist(), offset_pixels=shift, confidence=float(f[-1]), center_method='head_silhouette' if full_head else 'eyes', measured_center_x=center)
        result.append(record)
        if len(result)%250==0:print(f"Checked centering {len(result)}",flush=True)
    u.write(WORK/'centering.json',result)
    from collections import Counter
    print(dict(Counter(r['status'] for r in result)),flush=True)


def translate_portrait(image: Image.Image, shift: int) -> Image.Image:
    """Move existing photographed pixels; no resampling, redrawing or wrapping."""
    if image.size != (512,256) or image.mode != 'RGBA':
        raise ValueError('Review nonstandard portrait canvases separately')
    result = Image.new('RGBA', image.size, (0,0,0,0))
    result.paste(image, (shift,0))
    result.info.update(image.info)
    return result


def stage_centering() -> None:
    """Stage only bounded, single-face translations; retain every PNG credit."""
    u.lower_priority()
    records = []
    for record in u.read(WORK/'centering.json',[]):
        if record['status'] != 'centering_review_required':
            continue
        source = u.STATIC / record['url'].split('?')[0].removeprefix('/static/')
        if u.sha(source) != record['sha256']:
            continue
        image = Image.open(source)
        shift = record['offset_pixels']
        if abs(shift) > 32:
            continue  # large offsets require a separate source/crop review
        # Eyes and nose must remain inside the visible safe square. Outliers
        # still get a human review, never an inferred/new facial structure.
        landmarks=record['face_landmarks']
        if not all(128+8 <= x+shift <= 384-8 for x,y in landmarks):
            continue
        translated=translate_portrait(image,shift)
        metadata=PngImagePlugin.PngInfo()
        for key,value in image.info.items():
            if isinstance(value,str):metadata.add_text(key,value)
        metadata.add_text('Framing change','Horizontal integer translation only; original photographic pixels preserved. No generative edits.')
        target=WORK/'centered_staged'/(record['sha256'][:20]+'.png');target.parent.mkdir(exist_ok=True)
        translated.save(target,pnginfo=metadata,icc_profile=image.info.get('icc_profile'))
        center = record.get('measured_center_x', (landmarks[0][0]+landmarks[1][0])/2)
        assert abs(center+shift-256)<=.5
        records.append({**record,'staged':str(target.relative_to(WORK)),'staged_sha256':u.sha(target)})
    u.write(WORK/'centered_staged.json',records)
    # Show the largest offsets and all newly sourced studio photographs.
    review=[r for r in records if abs(r['offset_pixels'])>15 or r['verified_studio']]
    review.sort(key=lambda r:-abs(r['offset_pixels']))
    for start in range(0,len(review),48):
        page=Image.new('RGB',(1200,1050),'#eee');d=ImageDraw.Draw(page)
        for n,record in enumerate(review[start:start+48]):
            image=Image.open(WORK/record['staged']).convert('RGBA').crop((128,0,384,256)).resize((132,132))
            background=Image.new('RGBA',image.size,'#4d75af');background.alpha_composite(image)
            circle=Image.new('L',image.size);ImageDraw.Draw(circle).ellipse((0,0,131,131),fill=255)
            x,y=n%8*150,n//8*175;page.paste(background.convert('RGB'),(x+9,y),circle)
            d.text((x+3,y+134),record['names'][0][:23],fill='black');d.text((x+3,y+149),str(record['candidate_ids'][0])+' dx='+str(record['offset_pixels']),fill='black')
        dest=WORK/'centered_review';dest.mkdir(exist_ok=True);page.save(dest/f'{start//48:02}.jpg')
    print({'staged_paths':len(records),'representative_and_outlier_previews':len(review)},flush=True)


def publish_centering() -> None:
    """Publish reviewed translations with exact-current-URL/hash guards."""
    approval=u.read(WORK/'centering_approval.json',{})
    records=u.read(WORK/'centered_staged.json',[])
    assert approval.get('reviewed_source_hashes')==sorted(r['sha256'] for r in records), 'The exact staged set needs review'
    registry=u.pm.load();manifest_hash=u.sha(u.pm.MANIFEST_PATH)
    from app.services.us_portrait_policy import OFFICES, reviewed_paths
    licensed_parents=reviewed_paths(registry)
    stamp=u.pm.now_iso().replace(':','-');backup=WORK/'backups'/stamp;backup.mkdir(parents=True)
    shutil.copy2(u.pm.MANIFEST_PATH,backup/'portrait_manifest.json')
    credits=u.STATIC/'data/portrait_credits.json';shutil.copy2(credits,backup/'portrait_credits.json')
    changes=[];created=[];committed=False
    db=sqlite3.connect(u.DB,timeout=60)
    try:
        db.execute('BEGIN IMMEDIATE')
        assert u.sha(u.pm.MANIFEST_PATH)==manifest_hash,'Manifest changed during review'
        for record in records:
            old=record['url'];source=u.STATIC/old.split('?')[0].removeprefix('/static/');staged=WORK/record['staged']
            assert u.sha(source)==record['sha256'] and u.sha(staged)==record['staged_sha256']
            original=Image.open(source);image=Image.open(staged)
            assert image.tobytes()==translate_portrait(original,record['offset_pixels']).tobytes()
            assert image.info.get('icc_profile')==original.info.get('icc_profile')
            targets=[]
            for cid in record['candidate_ids']:
                actual=db.execute('select c.name,c.photo_url,o.type from candidates c join races r on r.id=c.race_id join offices o on o.id=r.office_id join states s on s.fips=o.state_fips where c.id=?',(cid,)).fetchone()
                # A newer official source may have superseded this framing audit.
                if actual and actual[2] in OFFICES and old not in licensed_parents:
                    continue
                if actual and actual[1]==old:targets.append((cid,actual[0]))
            if not targets:continue
            url='/static/images/portraits/us_centered/'+record['staged_sha256'][:24]+'.png'
            destination=u.STATIC/url.removeprefix('/static/');destination.parent.mkdir(exist_ok=True)
            if not destination.exists():shutil.copyfile(staged,destination);created.append(destination)
            old_asset=registry['assets'].get(old.split('?')[0],{})
            registry['assets'][url]={**old_asset,'status':old_asset.get('status','legacy_approved'),'class':old_asset.get('class','approved_cutout'),
                                     'sha256':record['staged_sha256'],'width':512,'height':256,'approved_at':u.pm.now_iso(),
                                     'centering':{'operation':'horizontal_translation','parent':old,'parent_sha256':record['sha256'],'dx':record['offset_pixels'],'method':record.get('center_method','eyes'),'generative':False,'photographic_pixels_unchanged':True},
                                     'centering_approved':True}
            pid=old_asset.get('person');person=registry['people'].get(pid,{})
            if person.get('canonical')==old:
                person['canonical']=url
                person.setdefault('history',[]).append({'path':old,'source':person.get('source'),'rights':person.get('rights'),'recipe':person.get('recipe'),'reason':'Centered existing photograph in circular crop','at':u.pm.now_iso()})
            for cid,name in targets:
                db.execute('update candidates set photo_url=? where id=?',(url,cid))
                changes.append({'id':cid,'name':name,'old':old,'new':url,'sha256':record['staged_sha256'],'dx':record['offset_pixels']})
        u.pm.save(registry)
        from ingestion.portrait_tool import write_credits
        write_credits();u.write(backup/'candidate_changes.json',changes)
        db.commit();committed=True
        prior=u.read(WORK/'centering_publication.json',[]);u.write(WORK/'centering_publication.json',prior+[{'at':u.pm.now_iso(),'backup':str(backup),'changes':changes}])
    except BaseException:
        if not committed:
            db.rollback();shutil.copy2(backup/'portrait_manifest.json',u.pm.MANIFEST_PATH);shutil.copy2(backup/'portrait_credits.json',credits)
            for path in created:path.unlink(missing_ok=True)
        raise
    finally:db.close()
    print({'candidate_entries_centered':len(changes),'image_paths':len({c['new'] for c in changes})},flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=['inventory','feeds','provenance','centering','stage_centering','publish_centering'])
    parser.add_argument('--full-head', action='store_true', help='Review the head silhouette (the default centering rule)')
    args=parser.parse_args()
    if args.full_head and args.command != 'centering':parser.error('--full-head applies only to centering')
    centering() if args.command == 'centering' else globals()[args.command]()
