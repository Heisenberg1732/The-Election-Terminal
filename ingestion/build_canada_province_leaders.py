"""Downloads and background-removes a real official/press photo for each
BC and Quebec party leader shown in the Canada province sidebar (see
renderCanadaProvinceSeatSummary in map_app.js) -- same real Wikimedia
Commons + rembg pipeline as process_scotland_candidate_photos.py, just
against this fixed, hand-picked list of 9 real people instead of a
results file, since there's no per-leader JSON record to read URLs from.

Each leader was looked up by hand against their own real Wikipedia page
(confirmed live 2026-10-07) and matched to the real party they led AT THE
TIME of the specific real election each province's summary panel shows:
- BC's panel shows the real 2024 general election, so BC Green is Sonia
  Furstenau (leader through that election -- she resigned in 2025, after
  it, and was succeeded by Emily Lowan; using Lowan here would show a
  leader who had nothing to do with the real 2024 results being
  displayed).
- Quebec's panel shows the real October 5, 2026 general election, so each
  Quebec leader is whoever led that party into THAT real election --
  Charles Milliard (PLQ, acclaimed Feb 2026 after Pablo Rodriguez's real
  Dec 2025 resignation), Christine Fréchette (ÉCF-CAQ, real leader
  since April 2026), Paul St-Pierre Plamondon (PQ), Éric Duhaime (PCOQ).
  Québec solidaire real has TWO co-spokespersons rather than a single
  leader (Ruba Ghazal and Sol Zanetti, both real, elected Nov 2025)
  -- both are fetched and shown side by side rather than picking one.

Outputs 512x256 bottom-anchored transparent PNGs under
app/static/images/canada_leaders/ -- the same real dimensions/framing
convention as every other party-leader photo in this app (see
hungary_candidates/leader_orban.png). map_app.js's own CANADA_PARTY_LEADERS
references these by their fixed, hand-written local path; a leader with no
entry (or whose fetch fails) falls back to this app's own generic
NO_PHOTO_AVATAR_URL silhouette at render time, per this app's own
no-fabricated-image rule.

Usage:
  python -m ingestion.build_canada_province_leaders [--dry-run]
"""
from __future__ import annotations

import argparse
import io
import subprocess

from PIL import Image
from rembg import new_session, remove

OUT_DIR = "app/static/images/canada_leaders"
CANVAS_W, CANVAS_H = 512, 256
_SESSION = new_session("bria-rmbg")
_USER_AGENT = "ElectionTerminalBot/1.0 (https://github.com/Heisenberg1732/2026-midterms-election-map)"

# slug -> (display name, real Wikimedia Commons source URL, found via that
# person's own English Wikipedia page's pageimages/original, confirmed
# live 2026-10-07).
LEADERS = {
    "eby": ("David Eby", "https://upload.wikimedia.org/wikipedia/commons/7/71/David_Eby%2C_BC_NDP_candidate_for_Vancouver-Point_Grey_%2854002997713%29_%28cropped%29.jpg"),
    "rustad": ("John Rustad", "https://upload.wikimedia.org/wikipedia/commons/c/c2/John_Rustad_2016.jpg"),
    "furstenau": ("Sonia Furstenau", "https://upload.wikimedia.org/wikipedia/commons/3/36/SoniaFurstenauCampaignOffice2024_%28cropped%29.jpg"),
    "frechette": ("Christine Fréchette", "https://upload.wikimedia.org/wikipedia/commons/d/d6/Christine_Fr%C3%A9chette_2024.jpg"),
    "milliard": ("Charles Milliard", "https://upload.wikimedia.org/wikipedia/commons/6/6c/A9306522-Modifier-30_%28cropped%29.jpg"),
    "plamondon": ("Paul St-Pierre Plamondon", "https://upload.wikimedia.org/wikipedia/commons/6/68/Paul.St-Pierre.Plamondon.cropped.jpg"),
    "duhaime": ("Éric Duhaime", "https://upload.wikimedia.org/wikipedia/commons/e/e6/%C3%89ric_Duhaime_2022-07-05_%28cropped%29.jpg"),
    "ghazal": ("Ruba Ghazal", "https://upload.wikimedia.org/wikipedia/commons/0/04/RubaGhazal_2.jpg"),
    "zanetti": ("Sol Zanetti", "https://upload.wikimedia.org/wikipedia/commons/a/ae/Sol_Zanetti.jpg"),
}


def _download(url: str) -> bytes:
    # Same curl-shellout workaround as process_scotland_candidate_photos.py
    # -- Wikimedia's own CDN 403s plain Python HTTP clients here, but not
    # curl with a descriptive UA (see that file's own docstring for the
    # confirmed-live details).
    result = subprocess.run(
        ["curl", "-sL", "--fail", "-A", _USER_AGENT, url], capture_output=True, timeout=30, check=True,
    )
    return result.stdout


def process_one(slug: str, url: str) -> str:
    content = _download(url)
    im = Image.open(io.BytesIO(content)).convert("RGBA")
    cut = remove(im, session=_SESSION)
    bbox = cut.getbbox()
    if bbox:
        cut = cut.crop(bbox)
    scale = min(CANVAS_W / cut.width, CANVAS_H / cut.height)
    new_w, new_h = max(1, int(cut.width * scale)), max(1, int(cut.height * scale))
    resized = cut.resize((new_w, new_h), Image.LANCZOS)
    canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    px, py = (CANVAS_W - new_w) // 2, CANVAS_H - new_h
    canvas.paste(resized, (px, max(0, py)), resized)
    out_path = f"{OUT_DIR}/{slug}.png"
    canvas.save(out_path)
    return f"/static/images/canada_leaders/{slug}.png"


def main(dry_run: bool) -> None:
    processed = failed = 0
    for i, (slug, (name, url)) in enumerate(LEADERS.items(), 1):
        label = f"[{i}/{len(LEADERS)}] {name}"
        print(f"{label}: starting...", flush=True)
        if dry_run:
            print(f"{label}: (dry-run) would fetch {url}")
            continue
        try:
            local_path = process_one(slug, url)
            print(f"{label}: {local_path}", flush=True)
            processed += 1
        except Exception as exc:
            print(f"{label}: FAILED ({exc.__class__.__name__}: {exc})", flush=True)
            failed += 1

    print("\n=== Summary ===")
    print(f"Processed: {processed}")
    print(f"Failed: {failed}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    main(args.dry_run)
