"""Backfill for the world-election portraits plan: turns the existing OPAQUE local photos (a studio backdrop that hides the party colour) into the program's standard transparent cutouts.

For every opaque file the inventory found:
  * the original is copied untouched into data/portrait_originals/ (rollback), never deleted from app/static;
  * the pipeline writes `<stem>_cut.png` next to it (512x256 RGBA canvas, party colour is chosen by the renderer behind it);
  * the manifest records it as `approved` with the ORIGINAL's provenance marked unrecorded (these photos predate the manifest -- nothing is invented), and an `upgrades` entry maps the old reference to the
    new file so `portrait_manifest.upgrade_refs` (called by atomic_write_json for every published data file) and `apply` rewrite references, including after a builder re-downloads the opaque thumbnail.
Verdicts other than "ok" are NOT published: they go to data/portrait_backfill_review.json with the pipeline's issues, and the old photo keeps being served.

  python -m ingestion.portrait_backfill run [--limit N] [--folder NAME]   # process, write sheets to data/portrait_sheets/
  python -m ingestion.portrait_backfill apply                              # rewrite references in static data files, the DB and map_app.js literals
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from PIL import Image

from ingestion import portrait_inventory, portrait_manifest, portrait_pipeline

ROOT = Path(__file__).resolve().parent.parent
ORIGINALS = ROOT / "data" / "portrait_originals"
SHEETS = ROOT / "data" / "portrait_sheets"
REVIEW = ROOT / "data" / "portrait_backfill_review.json"
STATIC = portrait_manifest.STATIC
LEGACY_MIN_EDGE = 150                      # the existing thumbnails are 300-ish px and shown at ~64-128 px; the 400 px floor is for NEW sourcing


def process_one(static_path: str, info: dict, segmenter, manifest: dict) -> dict:
    src = STATIC / static_path.removeprefix("/static/")
    data = src.read_bytes()
    result = portrait_pipeline.process(data, segmenter=segmenter, stage=None, name=src.stem, min_long_edge=LEGACY_MIN_EDGE)
    row = {"path": static_path, "verdict": result.verdict, "issues": result.issues}
    if result.verdict != "ok" or result.image is None:
        return row
    out = src.with_name(src.stem + "_cut.png")
    result.image.save(out, format="PNG", optimize=True)
    new_path = "/static/" + out.relative_to(STATIC).as_posix()
    ORIGINALS.mkdir(parents=True, exist_ok=True)
    backup = ORIGINALS / (static_path.strip("/").replace("/", "__"))
    if not backup.exists():
        shutil.copyfile(src, backup)
    manifest["assets"][new_path] = {
        "status": "approved", "class": "approved_cutout", "sha256": portrait_manifest.sha256_of(out), "width": result.image.width, "height": result.image.height,
        "source": portrait_manifest.UNRECORDED, "rights": portrait_manifest.UNRECORDED, "recipe": portrait_pipeline.RECIPE_VERSION,
        "derived_from": static_path, "original_sha256": result.source_sha256, "approved_at": portrait_manifest.now_iso(),
    }
    manifest.setdefault("upgrades", {})[static_path] = new_path
    row["new"] = new_path
    return row


def run(limit: int | None, folder: str | None) -> None:
    inventory = json.loads(portrait_inventory.OUT_JSON.read_text(encoding="utf-8"))
    manifest = portrait_manifest.load()
    todo = [(p, i) for p, i in inventory["assets"].items() if i["class"] == "opaque" and p not in manifest.get("upgrades", {}) and (not folder or f"/{folder}/" in p)]
    if limit:
        todo = todo[:limit]
    segmenter = portrait_pipeline.Segmenter()
    rows, ok = [], []
    for n, (path, info) in enumerate(todo, 1):
        try:
            row = process_one(path, info, segmenter, manifest)
        except Exception as exc:                                              # one bad file must not stop the batch
            row = {"path": path, "verdict": "error", "issues": [repr(exc)]}
        rows.append(row)
        if row.get("new"):
            ok.append(row)
        if n % 20 == 0:
            portrait_manifest.save(manifest)
            print(f"{n}/{len(todo)}", flush=True)
    portrait_manifest.save(manifest)
    REVIEW.write_text(json.dumps([r for r in rows if not r.get("new")], ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"published {len(ok)}; held for review {len(rows) - len(ok)} (data/portrait_backfill_review.json)")


def sheets() -> None:
    """Contact sheets (circle crops on party-style colours) of every cutout the backfill wrote, 40 per sheet, for the visual review gate."""
    manifest = portrait_manifest.load()
    items = sorted(manifest.get("upgrades", {}).items())
    SHEETS.mkdir(parents=True, exist_ok=True)
    colors = ["#0038B8", "#DC241F", "#159957", "#FFB000", "#6A1B9A"]
    for s in range(0, len(items), 40):
        chunk = items[s:s + 40]
        sheet = Image.new("RGB", (8 * 130, ((len(chunk) + 7) // 8) * 130), "white")
        for i, (old, new) in enumerate(chunk):
            canvas = Image.open(STATIC / new.removeprefix("/static/")).convert("RGBA")
            sheet.paste(portrait_pipeline.circle_preview(canvas, colors[i % 5], 120), ((i % 8) * 130 + 5, (i // 8) * 130 + 5))
        sheet.save(SHEETS / f"sheet_{s // 40:02d}.png")
        (SHEETS / f"sheet_{s // 40:02d}.txt").write_text("\n".join(f"{i}: {new}" for i, (_, new) in enumerate(chunk)), encoding="utf-8")
    print(f"{len(items)} cutouts on {(len(items) + 39) // 40} sheets")


def apply() -> None:
    n = portrait_manifest.upgrade_files()
    print(f"rewrote references in {n} file(s)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--limit", type=int)
    r.add_argument("--folder")
    sub.add_parser("sheets")
    sub.add_parser("apply")
    args = parser.parse_args(argv)
    {"run": lambda: run(args.limit, args.folder), "sheets": sheets, "apply": apply}[args.cmd]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
