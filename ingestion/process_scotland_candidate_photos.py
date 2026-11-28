"""Downloads and background-removes each Scottish Parliament constituency
winner's real photo (sourced by ingestion/find_scotland_candidate_photos.py
as a live upload.wikimedia.org URL) into a local, transparent-background
PNG under app/static/images/scotland_candidates/ -- same real convention
every other country's own per-candidate photo in this app already uses
(e.g. japan_candidates/winner_*.png: 300x300, background-removed via
rembg), so each candidate's own real party color actually shows through
behind their photo (see scotlandCandidatePhotoHtml's CSS `background:`)
instead of being fully hidden behind Wikipedia's own opaque studio
backdrop.

Only ever touches a `photo` field that's still a live http(s) URL --
already-local paths (starting with /static/) are left alone, so this is
safe to re-run after adding new photo URLs without reprocessing everything.

Usage:
  python -m ingestion.process_scotland_candidate_photos [--dry-run]
"""
from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import time

from PIL import Image
from rembg import new_session, remove

RESULTS_PATH = "app/static/data/scotland_parliament_constituency_results.json"
OUT_DIR = "app/static/images/scotland_candidates"
CANVAS = 300
# rembg.remove() creates a brand-new onnxruntime session (reloading the
# whole model from disk) on EVERY call unless one is explicitly passed in
# -- confirmed live: a 73-image run with no shared session ran for 38+
# minutes and grew to 6.4GB of memory before being killed, vs. ~2 minutes
# for 7 images when a session IS reused (see this file's own leader-photo
# sibling script's real timing). Created once, reused for every image.
_SESSION = new_session("bria-rmbg")


_USER_AGENT = "ElectionTerminalBot/1.0 (https://github.com/Heisenberg1732/2026-midterms-election-map)"


def _download(url: str) -> bytes:
    # Wikimedia's own upload/CDN servers 403 every plain Python HTTP client
    # tried here (httpx, with a browser-style UA and all) -- some real
    # TLS/HTTP fingerprint mismatch their edge WAF flags, confirmed live:
    # the exact same URL, same machine, same moment, gets a clean 200 from
    # curl every time. Shelling out to curl (already proven reliable all
    # session for this exact CDN) sidesteps that rather than fighting it.
    #
    # curl's own default User-Agent ("curl/8.x") gets rate-limited into 429s
    # under sustained use, per Wikimedia's own published policy
    # (meta.wikimedia.org/wiki/User-Agent_policy), which explicitly asks for
    # a descriptive UA and throttles generic/absent ones harder -- confirmed
    # live: a real batch run of this exact script hit 429 on 33/73 images,
    # and the identical URLs immediately returned 200 once a descriptive UA
    # was added.
    result = subprocess.run(
        ["curl", "-sL", "--fail", "-A", _USER_AGENT, url], capture_output=True, timeout=30, check=True,
    )
    return result.stdout


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")


def process_one(name: str, url: str) -> str | None:
    content = _download(url)
    im = Image.open(io.BytesIO(content)).convert("RGBA")
    cut = remove(im, session=_SESSION)
    bbox = cut.getbbox()
    if bbox:
        cut = cut.crop(bbox)
    # Square canvas, person's real cutout scaled to fit (preserving aspect),
    # centered horizontally, aligned to the bottom (same "shoulders at the
    # frame's bottom edge" framing already used for leader photos).
    scale = min(CANVAS / cut.width, CANVAS / cut.height)
    new_w, new_h = max(1, int(cut.width * scale)), max(1, int(cut.height * scale))
    resized = cut.resize((new_w, new_h), Image.LANCZOS)
    canvas = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    px, py = (CANVAS - new_w) // 2, CANVAS - new_h
    canvas.paste(resized, (px, max(0, py)), resized)
    out_path = f"{OUT_DIR}/winner_{_slug(name)}.png"
    canvas.save(out_path)
    return f"/static/images/scotland_candidates/winner_{_slug(name)}.png"


def main(dry_run: bool) -> None:
    with open(RESULTS_PATH, encoding="utf-8") as f:
        results = json.load(f)

    processed = skipped = failed = 0
    entries = list(results.items())
    for i, (code, entry) in enumerate(entries, 1):
        winner = entry.get("winner") or {}
        photo = winner.get("photo")
        if not photo or not photo.startswith("http"):
            skipped += 1
            continue
        label = f"[{i}/{len(entries)}] {winner['name']} ({entry['name']})"
        print(f"{label}: starting...", flush=True)
        try:
            local_path = process_one(winner["name"], photo)
            print(f"{label}: {local_path}", flush=True)
            if not dry_run:
                winner["photo"] = local_path
            processed += 1
        except Exception as exc:
            print(f"{label}: FAILED ({exc.__class__.__name__}: {exc})", flush=True)
            failed += 1
        time.sleep(0.5)

    if not dry_run:
        with open(RESULTS_PATH, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)

    print("\n=== Summary ===")
    print(f"Processed: {processed}")
    print(f"Skipped (no live URL): {skipped}")
    print(f"Failed: {failed}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    main(args.dry_run)
