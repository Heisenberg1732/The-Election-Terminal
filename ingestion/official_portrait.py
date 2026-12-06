"""Portraits taken from a candidate's own official campaign site or from a government page, published through the same cutout pipeline as the Commons ones.

The owner's instruction (2026-12-06): where Wikimedia Commons has no usable photograph, look at official campaign sites and at the government pictures of whatever
office the person has held. Nothing is hotlinked; the image is downloaded once, reviewed by eye (posed, clean, professional -- never mid-speech), cut out on the
512x256 canvas, and recorded in ingestion/portrait_manifest.json with the page it came from so it reaches the credits list.

  python -m ingestion.official_portrait publish --pid ID --name "Full Name" --state ID --image FILE --source-url URL --kind campaign|government
        --evidence "how identity was confirmed" [--qid Q123] [--override x0,y0,x1,y1] [--dry-run]
  python -m ingestion.official_portrait apply [--dry-run]     # link every recorded portrait to the U.S. candidate rows of that name and state (idempotent)

`apply` changes the database: **run it again on the server after a publish.**
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from ingestion import portrait_manifest, portrait_pipeline
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
PORTRAIT_DIR = ROOT / "app" / "static" / "images" / "portraits"
DB_PATH = ROOT / "data" / "election.db"
LINKS_PATH = ROOT / "ingestion" / "us_official_portraits.json"
JOURNAL_PATH = ROOT / "data" / "us_official_portrait_journal.json"   # candidate id -> the photo_url it had before (revert)
KINDS = {"campaign": "official campaign website", "government": "government page"}


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return re.sub(r"[^a-z ]", "", "".join(ch for ch in text if not unicodedata.combining(ch)).lower()).strip()


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def load_links() -> list[dict]:
    try:
        return json.loads(LINKS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def publish(*, pid: str, names: list[str], state: str | None, image: Path, source_url: str, kind: str, evidence: str, qid: str | None = None,
            override: tuple[int, int, int, int] | None = None, dry_run: bool = False, segmenter=None) -> dict:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {sorted(KINDS)}")
    if not source_url.startswith("https://"):
        raise ValueError("the page the picture came from is required")
    if len(evidence.strip()) < 20:
        raise ValueError("written identity evidence is required")
    data = image.read_bytes()
    segmenter = segmenter or portrait_pipeline.Segmenter()
    with tempfile.TemporaryDirectory() as tmp:
        result = portrait_pipeline.process(data, segmenter=segmenter, stage=Path(tmp), name=pid, override=override)
        if result.verdict != "ok" or result.image is None:
            raise ValueError(f"pipeline verdict {result.verdict}: {'; '.join(result.issues)}")
        report = {"pid": pid, "verdict": result.verdict, "notes": result.issues}
        if dry_run:
            return {**report, "dry_run": True}
        PORTRAIT_DIR.mkdir(parents=True, exist_ok=True)
        final = PORTRAIT_DIR / f"{pid}.png"
        tmp_final = final.with_suffix(".tmp")
        shutil.copyfile(Path(tmp) / f"{pid}.png", tmp_final)
        tmp_final.replace(final)
    manifest = portrait_manifest.load()
    static_path = f"/static/images/portraits/{pid}.png"
    source = {"title": image.name, "url": source_url, "file_page": source_url, "kind": KINDS[kind], "original_sha256": result.source_sha256, "width": None, "height": None}
    rights = {"license": f"{KINDS[kind]} photograph, used at the site owner's direction", "attribution_required": False, "author": None,
              "modification_notice": "cropped and background-removed for display", "checked_at": datetime.now(timezone.utc).isoformat()}
    portrait_manifest.publish(manifest, pid=pid, names=names, qid=qid, evidence=evidence, source=source, rights=rights, static_path=static_path, derivative=final,
                              recipe={"version": portrait_pipeline.RECIPE_VERSION, "model": segmenter.model, "key": result.recipe_key}, quality={**result.metrics, "notes": result.issues})
    manifest["people"][pid]["country"] = "USA" if state else manifest["people"][pid].get("country", "")
    portrait_manifest.save(manifest)
    if state:
        links = [l for l in load_links() if l["pid"] != pid]
        links.append({"pid": pid, "name": re.sub(r"\s*\(U\.S\.\)$", "", names[0]), "state": state, "path": static_path, "sourceUrl": source_url, "kind": kind})
        atomic_write_json(LINKS_PATH, sorted(links, key=lambda l: (l["state"], l["name"])))
    return {**report, "path": static_path}


def _district_key(district) -> str:
    from app.services.wikipedia_legislative import norm_district_id
    return norm_district_id(re.sub(r"^0+(?=[A-Za-z])", "", str(district or "")))


def apply_links(dry_run: bool = False, db_path: Path = DB_PATH) -> int:
    """Points the candidate rows of each recorded person (same name, same state; and, for a state legislator, the same chamber and district) at their portrait. Returns how many rows changed."""
    db = sqlite3.connect(db_path)
    changed = 0
    by_state: dict[str, list] = {}
    try:
        journal = _load(JOURNAL_PATH, {})
        for link in load_links():
            if not (PORTRAIT_DIR / Path(link["path"]).name).exists():
                print(f"skip {link['name']}: portrait file missing")
                continue
            if link["state"] not in by_state:
                by_state[link["state"]] = db.execute(
                    "select c.id, c.name, c.photo_url, o.type, o.district from candidates c join races r on r.id = c.race_id join offices o on o.id = r.office_id join states s on s.fips = o.state_fips where s.abbr = ?",
                    (link["state"],)).fetchall()
            hits = []
            for cid, name, photo, otype, district in by_state[link["state"]]:
                if fold(name) != fold(link["name"]) or photo == link["path"]:
                    continue
                if link.get("district") is not None:                      # a state legislator: only the candidate of this chamber and district
                    chamber = "upper" if otype == "STATE_LEG_UPPER" else "lower" if otype in ("STATE_LEG_LOWER", "STATE_HOUSE") else None
                    if chamber != link.get("chamber") or _district_key(district) != _district_key(link["district"]):
                        continue
                hits.append((cid, photo))
            if hits and not dry_run:
                db.executemany("update candidates set photo_url = ? where id = ?", [(link["path"], cid) for cid, _ in hits])
                for cid, old in hits:
                    journal.setdefault(str(cid), old)                       # the photo the row had before the first link (for a revert)
            changed += len(hits)
            if hits and not link["pid"].startswith("usleg-"):
                print(f"{link['name']} ({link['state']}): {len(hits)} row(s)")
        if not dry_run:
            atomic_write_json(JOURNAL_PATH, journal)
            db.commit()
    finally:
        db.close()
    return changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--pid", required=True)
    p.add_argument("--name", action="append", required=True)
    p.add_argument("--state")
    p.add_argument("--image", required=True, type=Path)
    p.add_argument("--source-url", required=True)
    p.add_argument("--kind", required=True, choices=sorted(KINDS))
    p.add_argument("--evidence", required=True)
    p.add_argument("--qid")
    p.add_argument("--override")
    p.add_argument("--dry-run", action="store_true")
    k = sub.add_parser("link", help="record an already published portrait (e.g. a Commons one) so `apply` links it to the candidate rows")
    k.add_argument("--pid", required=True)
    k.add_argument("--name", required=True)
    k.add_argument("--state", required=True)
    k.add_argument("--source-url", required=True)
    k.add_argument("--kind", default="commons")
    a = sub.add_parser("apply")
    a.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "link":
        links = [l for l in load_links() if l["pid"] != args.pid]
        links.append({"pid": args.pid, "name": args.name, "state": args.state, "path": f"/static/images/portraits/{args.pid}.png", "sourceUrl": args.source_url, "kind": args.kind})
        atomic_write_json(LINKS_PATH, sorted(links, key=lambda l: (l["state"], l["name"])))
        return 0
    if args.cmd == "apply":
        print(f"{apply_links(args.dry_run)} candidate row(s) updated")
        return 0
    override = tuple(int(v) for v in args.override.split(",")) if args.override else None
    print(json.dumps(publish(pid=args.pid, names=args.name, state=args.state, image=args.image, source_url=args.source_url, kind=args.kind, evidence=args.evidence,
                             qid=args.qid, override=override, dry_run=args.dry_run), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
