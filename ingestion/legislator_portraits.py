"""Official portraits of state legislators who are on the 2026 ballot: the photograph each legislature's own member page publishes.

Source: the Open States people repository (public domain; https://github.com/openstates/people, `data/<state>/legislature/*.yml`) lists every sitting member with the `image` the legislature
itself serves. A candidate in the database is matched to a member only when the STATE, the CHAMBER, the DISTRICT and the NAME all agree -- the identity check is the legislature's own roster.
Each photograph goes through the same cutout pipeline as every other portrait (512x256 transparent canvas, ingestion/portrait_pipeline.py) and is recorded in ingestion/portrait_manifest.json with
the page it came from, so it reaches the credits list; nothing is hotlinked.

Skipped, never forced: a source whose picture is shared by two or more members of one state (a "no photo" placeholder), one the pipeline refuses (too small, no clear subject), a person whose
candidate row already has a photograph. Challengers and new candidates have no roster: they stay without a portrait until an official source exists.

  python -m ingestion.legislator_portraits plan   PEOPLE_DIR WORKDIR              # match candidates to members -> WORKDIR/plan.json
  python -m ingestion.legislator_portraits fetch  WORKDIR [--workers 6]            # download the photographs -> WORKDIR/images/
  python -m ingestion.legislator_portraits publish WORKDIR [--limit N]            # cut out, record in the manifest, write the link records (resumable)
  python -m ingestion.legislator_portraits sheet  WORKDIR OUT.png [--start N] [--count 80]      # contact sheet of published portraits for a visual check

Then `python -m ingestion.official_portrait apply` (database; **run it again on the server after a publish**) and `python -m ingestion.portrait_tool credits`.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import tempfile
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
import yaml
from PIL import Image

from app.db import SessionLocal
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, State
from app.services.wikipedia_legislative import norm_district_id
from ingestion import official_portrait as op
from ingestion import portrait_manifest, portrait_pipeline
from ingestion.atomic_write import atomic_write_json

HEADERS = {"User-Agent": "election-map-builder/1.0"}
ELECTION_DAY = "2026-11-03"
MIN_EDGE = 280
CHAMBER = {OfficeType.STATE_LEG_UPPER: "upper", OfficeType.STATE_LEG_LOWER: "lower", OfficeType.STATE_HOUSE: "lower"}


def _words(name: str) -> list[str]:
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", text)
    return re.sub(r"[^a-z ]", "", text).split()


def name_key(name: str) -> tuple[str, str] | None:
    w = _words(name)
    return (w[0], w[-1]) if len(w) >= 2 else None


def district_key(district) -> str:
    return norm_district_id(re.sub(r"^0+(?=[A-Za-z])", "", str(district)))


def load_roster(people: Path) -> dict[tuple[str, str, str], list[dict]]:
    """(state abbr lower, chamber, normalised district) -> members holding or about to hold the seat (role not ended by election day), with the photograph their legislature serves."""
    roster: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for path in sorted(people.glob("data/*/legislature/*.yml")):
        person = yaml.safe_load(path.read_text(encoding="utf-8"))
        image = person.get("image")
        if not image or not str(image).startswith("https://"):
            continue
        links = [l.get("url") for l in person.get("links", []) if l.get("url")]
        for role in person.get("roles", []):
            if role.get("type") in ("upper", "lower") and (not role.get("end_date") or str(role["end_date"]) > ELECTION_DAY):
                roster[(path.parts[-3], role["type"], district_key(role["district"]))].append(
                    {"name": person["name"], "image": str(image), "page": (links[0] if links else None) or f"https://openstates.org/person/{person['id'].split('/')[-1]}/", "openstates": person["id"]})
    return roster


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))).strip("-")


def plan(people: Path, work: Path) -> int:
    roster = load_roster(people)
    people_rows: dict[str, dict] = {}
    with SessionLocal() as db:
        abbr = {s.fips: s.abbr.lower() for s in db.query(State).all()}
        q = (db.query(Candidate.id, Candidate.name, Candidate.photo_url, Office.state_fips, Office.type, Office.district)
             .join(Race, Candidate.race_id == Race.id).join(Office, Race.office_id == Office.id)
             .filter(Office.type.in_(list(CHAMBER)), Race.election_type == ElectionType.GENERAL))
        for cid, name, photo, fips, otype, district in q:
            if photo:
                continue
            chamber = CHAMBER[otype]
            members = roster.get((abbr.get(fips, ""), chamber, district_key(district)), [])
            hits = [m for m in members if name_key(m["name"]) and name_key(m["name"]) == name_key(name)]
            if len(hits) != 1:
                continue
            m = hits[0]
            pid = f"usleg-{abbr[fips]}-{chamber}-{district_key(district).lower()}-{slug(m['name'])}"
            entry = people_rows.setdefault(pid, {"pid": pid, "name": name, "member": m["name"], "state": abbr[fips].upper(), "chamber": chamber, "district": district,
                                                 "image": m["image"], "page": m["page"], "openstates": m["openstates"], "candidate_ids": []})
            entry["candidate_ids"].append(cid)
    work.mkdir(parents=True, exist_ok=True)
    atomic_write_json(work / "plan.json", sorted(people_rows.values(), key=lambda e: e["pid"]))
    print(f"{len(people_rows)} people (candidates without a photo whose state, chamber, district and name match a sitting member with an official photograph)")
    return len(people_rows)


def _download(entry: dict, images: Path) -> tuple[str, str]:
    target = images / f"{entry['pid']}.bin"
    if target.exists() and target.stat().st_size > 0:
        return entry["pid"], "have"
    for attempt in range(3):
        try:
            r = requests.get(entry["image"], headers=HEADERS, timeout=25)
            if r.status_code == 200 and (r.content[:3] == bytes([0xFF, 0xD8, 0xFF]) or r.content[1:4] == b"PNG" or r.content[:4] == b"RIFF"):
                target.write_bytes(r.content)
                return entry["pid"], "ok"
            if r.status_code in (404, 403, 410):
                return entry["pid"], f"http {r.status_code}"
        except requests.RequestException:
            pass
        time.sleep(1.5 * (attempt + 1))
    return entry["pid"], "failed"


def fetch(work: Path, workers: int) -> None:
    entries = json.loads((work / "plan.json").read_text(encoding="utf-8"))
    images = work / "images"
    images.mkdir(exist_ok=True)
    results: dict[str, int] = defaultdict(int)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, (pid, status) in enumerate(pool.map(lambda e: _download(e, images), entries), 1):
            results[status] += 1
            if n % 250 == 0:
                print(n, dict(results), flush=True)
    print(dict(results))


def _flat(data: bytes) -> bytes:
    img = Image.open(io.BytesIO(data))
    img.load()
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        alpha = img.getchannel("A")
        if sum(1 for v in alpha.getdata() if v < 250) / (img.width * img.height) < 0.05:
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=alpha)
            img = bg
    else:
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _save_all(manifest, links, state_file: Path, done: dict) -> None:
    """Writes the manifest, the link records and the progress file; Windows can refuse a file replace for a moment while another program reads the file, so each write is retried."""
    for write in (lambda: portrait_manifest.save(manifest), lambda: atomic_write_json(op.LINKS_PATH, sorted(links, key=lambda l: (l["state"], l["name"]))),
                  lambda: atomic_write_json(state_file, done)):
        for attempt in range(8):
            try:
                write()
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(3)


def publish(work: Path, limit: int | None) -> None:
    entries = json.loads((work / "plan.json").read_text(encoding="utf-8"))
    images = work / "images"
    state_file = work / "published.json"
    done = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    shared: dict[str, set[str]] = defaultdict(set)                    # (state, source sha) -> the people who use it: a picture shared by several is a placeholder
    raw: dict[str, bytes] = {}
    for e in entries:
        f = images / f"{e['pid']}.bin"
        if f.exists():
            data = f.read_bytes()
            raw[e["pid"]] = data
            shared[f"{e['state']}:{hashlib.sha256(data).hexdigest()}"].add(e["pid"])
    manifest = portrait_manifest.load()
    segmenter = portrait_pipeline.Segmenter()
    links = op.load_links()
    link_pids = {l["pid"] for l in links}
    tried = 0
    t0 = time.time()
    for e in entries:
        pid = e["pid"]
        if pid in done or pid not in raw:
            continue
        if limit is not None and tried >= limit:
            break
        tried += 1
        data = raw[pid]
        if len(shared[f"{e['state']}:{hashlib.sha256(data).hexdigest()}"]) > 1:
            done[pid] = "placeholder (the same picture is served for several members)"
            continue
        try:
            result = portrait_pipeline.process(_flat(data), segmenter=segmenter, stage=Path(tempfile.mkdtemp()), name=pid, min_long_edge=MIN_EDGE)
        except Exception as exc:                                          # a corrupt or unreadable image is skipped, never fatal
            done[pid] = f"unreadable: {str(exc)[:80]}"
            continue
        if result.verdict != "ok" or result.image is None:
            done[pid] = f"{result.verdict}: {'; '.join(result.issues)[:100]}"
            continue
        final = op.PORTRAIT_DIR / f"{pid}.png"
        final.parent.mkdir(parents=True, exist_ok=True)
        result.image.save(final)
        static_path = f"/static/images/portraits/{pid}.png"
        source = {"title": f"{e['member']} official legislature photograph", "url": e["page"], "file_page": e["page"], "kind": "government page",
                  "original_sha256": result.source_sha256, "width": None, "height": None}
        rights = {"license": "government page photograph, used at the site owner's direction", "attribution_required": False, "author": None,
                  "modification_notice": "cropped and background-removed for display", "checked_at": portrait_manifest.now_iso()}
        evidence = (f"{e['member']} is the sitting member for {e['state']} {e['chamber']} district {e['district']} on the Open States roster (identity: state, chamber, district and name agree with the "
                    f"2026 candidate); photograph served by the legislature at {e['image']}")
        portrait_manifest.publish(manifest, pid=pid, names=[f"{e['name']} ({e['state']} {e['chamber']} {e['district']})"], qid=None, evidence=evidence, source=source, rights=rights,
                                  static_path=static_path, derivative=final, recipe={"version": portrait_pipeline.RECIPE_VERSION, "model": segmenter.model, "key": result.recipe_key},
                                  quality={**result.metrics, "notes": result.issues})
        manifest["people"][pid]["country"] = "USA"
        if pid not in link_pids:
            links.append({"pid": pid, "name": e["name"], "state": e["state"], "chamber": e["chamber"], "district": e["district"], "path": static_path, "sourceUrl": e["page"], "kind": "government"})
            link_pids.add(pid)
        done[pid] = "ok"
        if tried % 50 == 0:
            _save_all(manifest, links, state_file, done)
            print(f"{tried} processed ({sum(1 for v in done.values() if v == 'ok')} published) {time.time() - t0:.0f}s", flush=True)
    _save_all(manifest, links, state_file, done)
    reasons: dict[str, int] = defaultdict(int)
    for v in done.values():
        reasons[v.split(":")[0][:40]] += 1
    print(dict(reasons))


def sheet(work: Path, out: Path, start: int, count: int) -> None:
    done = json.loads((work / "published.json").read_text(encoding="utf-8"))
    pids = [p for p, v in sorted(done.items()) if v == "ok"][start:start + count]
    cols = 10
    tile_w, tile_h, label_h = 192, 96, 14
    rows = (len(pids) + cols - 1) // cols
    from PIL import ImageDraw
    img = Image.new("RGB", (cols * tile_w, rows * (tile_h + label_h)), "#6b7a99")
    draw = ImageDraw.Draw(img)
    for i, pid in enumerate(pids):
        x, y = (i % cols) * tile_w, (i // cols) * (tile_h + label_h)
        portrait = Image.open(op.PORTRAIT_DIR / f"{pid}.png").convert("RGBA").resize((tile_w, tile_h))
        img.paste(portrait, (x, y), portrait)
        draw.text((x + 2, y + tile_h), pid[6:36], fill="white")
    img.save(out)
    print(f"{len(pids)} portraits -> {out}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("people", type=Path); p.add_argument("work", type=Path)
    f = sub.add_parser("fetch"); f.add_argument("work", type=Path); f.add_argument("--workers", type=int, default=6)
    b = sub.add_parser("publish"); b.add_argument("work", type=Path); b.add_argument("--limit", type=int)
    s = sub.add_parser("sheet"); s.add_argument("work", type=Path); s.add_argument("out", type=Path); s.add_argument("--start", type=int, default=0); s.add_argument("--count", type=int, default=80)
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        plan(args.people, args.work)
    elif args.cmd == "fetch":
        fetch(args.work, args.workers)
    elif args.cmd == "publish":
        publish(args.work, args.limit)
    else:
        sheet(args.work, args.out, args.start, args.count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
