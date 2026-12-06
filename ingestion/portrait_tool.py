"""Command-line entry point for the world-election portraits workflow (improvements.txt, WORLD ELECTION PORTRAITS). Plain local Python: no model/API calls except the optional local rembg session.

  python -m ingestion.portrait_tool inventory            # read-only coverage inventory -> data/portrait_inventory.{json,txt}
  python -m ingestion.portrait_tool seed                 # register measured-good legacy cutouts in the manifest (idempotent)
  python -m ingestion.portrait_tool discover "Name" [--qid Q123]   # leads / shortlist for a person (queues a review entry; never accepts)
  python -m ingestion.portrait_tool publish --qid Q123 --name "Display Name" --country ISR --evidence "..." [--file "File:X.jpg"] [--dry-run]
  python -m ingestion.portrait_tool credits              # write app/static/data/portrait_credits.json from the manifest
  python -m ingestion.portrait_tool coverage             # approved / legacy / missing per country, from the inventory and the manifest

`publish` re-derives the portrait from the verified Commons file into a temp staging directory, refuses anything the pipeline flags, and only then copies the canonical PNG into
app/static/images/portraits/<qid>.png and records provenance. `--dry-run` runs everything except the final copy and the manifest write.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

from ingestion import portrait_inventory, portrait_manifest, portrait_pipeline, portrait_sources
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
PORTRAIT_DIR = ROOT / "app" / "static" / "images" / "portraits"
CREDITS_PATH = ROOT / "app" / "static" / "data" / "portrait_credits.json"


def publish_person(*, qid: str, names: list[str], country: str, evidence: str, file_title: str | None = None, dry_run: bool = False, previous_path: str | None = None, min_long_edge: int | None = None, override: tuple[int, int, int, int] | None = None,
                   segmenter: portrait_pipeline.Segmenter | None = None, portrait_dir: Path = PORTRAIT_DIR, manifest_path: Path = portrait_manifest.MANIFEST_PATH) -> dict:
    """Discovers (or takes) the source file, runs the pipeline into a temp directory, and publishes the canonical derivative. Returns a report dict; raises ValueError when something must stay in review."""
    if file_title:
        # An explicitly reviewed official portrait need not be Wikidata's P18
        # (which often points at a candid event photograph). Keep the same
        # identity, licence, resolution and visual-review gates.
        infos = portrait_sources.commons_info([file_title])
        candidates = [{**info, "assessment": portrait_sources.score(info, min_long_edge)} for info in infos.values()]
    else:
        candidates = portrait_sources.shortlist(qid)
    candidates = [c for c in candidates if c["assessment"]["acceptable"]]
    if not candidates:
        raise ValueError("no acceptable, freely licensed Commons file for this item" + (f" matching {file_title!r}" if file_title else ""))
    chosen = candidates[0]
    approval = portrait_sources.accept(chosen, qid=qid, identity_evidence=evidence, min_long_edge=min_long_edge)
    data = portrait_sources.download(portrait_sources.thumb_url(chosen["title"]))
    segmenter = segmenter or portrait_pipeline.Segmenter()
    with tempfile.TemporaryDirectory() as tmp:
        result = portrait_pipeline.process(data, segmenter=segmenter, stage=Path(tmp), name=qid, override=override, **({"min_long_edge": min_long_edge} if min_long_edge else {}))
        if result.verdict != "ok" or result.image is None:
            raise ValueError(f"pipeline verdict {result.verdict}: {'; '.join(result.issues)}")
        report = {"qid": qid, "source": chosen["title"], "license": chosen["license"], "verdict": result.verdict, "notes": result.issues, "recipe_key": result.recipe_key}
        if dry_run:
            return {**report, "dry_run": True}
        portrait_dir.mkdir(parents=True, exist_ok=True)
        final = portrait_dir / f"{qid}.png"
        staged = Path(tmp) / f"{qid}.png"
        tmp_final = final.with_suffix(".tmp")
        shutil.copyfile(staged, tmp_final)
        tmp_final.replace(final)                                              # atomic publish
    manifest = portrait_manifest.load(manifest_path)
    static_path = f"/static/images/portraits/{qid}.png"
    portrait_manifest.publish(
        manifest, pid=qid, names=names, qid=qid, evidence=evidence, source={**approval["source"], "original_sha256": result.source_sha256}, rights=approval["rights"], static_path=static_path, derivative=final,
        recipe={"version": portrait_pipeline.RECIPE_VERSION, "model": segmenter.model, "key": result.recipe_key}, quality={**result.metrics, "notes": result.issues}, previous_path=previous_path)
    manifest["people"][qid]["country"] = country
    portrait_manifest.save(manifest, manifest_path)
    return {**report, "path": static_path}


def unpublish_person(qid: str, reason: str, *, portrait_dir: Path = PORTRAIT_DIR, manifest_path: Path = portrait_manifest.MANIFEST_PATH) -> dict:
    """Withdraws a published portrait after review found a defect (microphone in front of the face, a surviving backdrop patch, ...): the file is removed, the manifest keeps the record with the reason, and
    country adapters fall back to their previous (legacy) photo or the placeholder because the manifest no longer resolves the person. Nothing is deleted from the legacy folders."""
    manifest = portrait_manifest.load(manifest_path)
    person = manifest["people"].get(qid)
    if not person or not person.get("canonical"):
        raise ValueError(f"{qid} has no published portrait")
    path = person["canonical"]
    manifest["assets"].setdefault(path, {})["status"] = "withdrawn"
    manifest["assets"][path]["withdrawn_reason"] = reason
    manifest["assets"][path]["withdrawn_at"] = portrait_manifest.now_iso()
    person.setdefault("history", []).append({"path": path, "withdrawn": reason, "at": portrait_manifest.now_iso()})
    person["canonical"] = None
    portrait_manifest.save(manifest, manifest_path)
    (portrait_dir / Path(path).name).unlink(missing_ok=True)
    return {"qid": qid, "withdrawn": path, "reason": reason}


def write_credits(path: Path = CREDITS_PATH) -> int:
    rows = portrait_manifest.credits()
    atomic_write_json(path, {"note": "Reviewed portrait sources, authors, licences and modifications. Photographs are cropped and background-removed for display; each row records its source and reuse terms.", "credits": rows})
    return len(rows)


def coverage_report() -> str:
    """Per image folder: approved cutouts (legacy or new), opaque photos awaiting processing, broken references -- the running coverage report the plan asks for. Counts are distinct files, not people."""
    inventory = json.loads(portrait_inventory.OUT_JSON.read_text(encoding="utf-8")) if portrait_inventory.OUT_JSON.exists() else portrait_inventory.build_inventory()
    manifest = portrait_manifest.load()
    people = manifest["people"]
    lines = [f"Portrait coverage: {len(manifest['assets'])} approved assets in the manifest ({len(people)} people processed through the pipeline), "
             f"{sum(1 for a in inventory['assets'].values() if a['class'] == 'opaque')} opaque files still to process.", ""]
    by_folder: dict[str, dict[str, int]] = {}
    for path, info in inventory["assets"].items():
        folder = portrait_inventory._country_of(path)
        counts = by_folder.setdefault(folder, {"approved": 0, "opaque": 0, "other": 0})
        if info["class"] == "approved_cutout":
            counts["approved"] += 1
        elif info["class"] == "opaque":
            counts["opaque"] += 1
        else:
            counts["other"] += 1
    for folder, counts in sorted(by_folder.items()):
        lines.append(f"  {folder:34s} approved {counts['approved']:5d}   opaque (to process) {counts['opaque']:4d}   other {counts['other']:3d}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("inventory")
    sub.add_parser("seed")
    sub.add_parser("credits")
    sub.add_parser("coverage")
    d = sub.add_parser("discover")
    d.add_argument("name")
    d.add_argument("--qid")
    d.add_argument("--country", default="")
    u = sub.add_parser("unpublish")
    u.add_argument("--qid", required=True)
    u.add_argument("--reason", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--qid", required=True)
    p.add_argument("--name", action="append", required=True)
    p.add_argument("--country", required=True)
    p.add_argument("--evidence", required=True)
    p.add_argument("--file")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--override", help="reviewed head-and-shoulders crop box in source pixels: x0,y0,x1,y1 (for a wide or seated photograph)")
    p.add_argument("--min-edge", type=int, help="accept a smaller reviewed file (long edge in pixels); the only free photo of some candidates is small")
    args = parser.parse_args(argv)
    if args.cmd == "inventory":
        portrait_inventory.main()
    elif args.cmd == "seed":
        inventory = json.loads(portrait_inventory.OUT_JSON.read_text(encoding="utf-8")) if portrait_inventory.OUT_JSON.exists() else portrait_inventory.build_inventory()
        manifest = portrait_manifest.load()
        added = portrait_manifest.register_legacy(manifest, inventory)
        portrait_manifest.save(manifest)
        print(f"registered {added} legacy cutouts ({len(manifest['assets'])} assets in the manifest)")
    elif args.cmd == "credits":
        print(f"wrote {write_credits()} credits")
    elif args.cmd == "coverage":
        print(coverage_report())
    elif args.cmd == "discover":
        if not args.qid:
            for lead in portrait_sources.search_people(args.name):
                print(f"lead: {lead['qid']}  {lead['label']}  -- {lead['description']}")
            print("Verify the right item, then re-run with --qid.")
            return 0
        found = portrait_sources.shortlist(args.qid)
        for c in found:
            a = c["assessment"]
            print(f"{c['title']}  {c['width']}x{c['height']}  {c['license']}  score {a['score']}  {'OK' if a['acceptable'] else 'NO: ' + '; '.join(a['reasons'])}")
        portrait_sources.queue_for_review(args.name, args.country, args.qid, found)
        print(f"queued for review ({len(found)} candidate file(s)); nothing accepted.")
    elif args.cmd == "unpublish":
        print(json.dumps(unpublish_person(args.qid, args.reason), ensure_ascii=False))
    elif args.cmd == "publish":
        report = publish_person(qid=args.qid, names=args.name, country=args.country, evidence=args.evidence, file_title=args.file, dry_run=args.dry_run, min_long_edge=args.min_edge, override=tuple(int(v) for v in args.override.split(",")) if args.override else None)
        print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
