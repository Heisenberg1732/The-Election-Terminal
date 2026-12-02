"""Portraits for the territory governor candidates (Guam, the U.S. Virgin Islands, the Northern Mariana Islands).

The same cutout pipeline as every other portrait (ingestion/portrait_pipeline.py: local background removal, head-and-shoulders framing, a transparent 512x256 canvas), fed from the sources listed in SOURCES
-- official government portraits and public-domain government photographs on Wikimedia Commons, and portraits a campaign or an election office publishes itself (each with its recorded author and licence terms). Nothing is hotlinked, nothing is generated. A
photograph that is not a posed portrait is not published (the owner's rule), so every staged result is looked at before `publish` is allowed to use it: only the names in APPROVED are published.
Candidates with no usable portrait stay on the "no photo" silhouette.

  python -m ingestion.territory_portraits stage      # download + cut out + write previews to data/territory_portraits/stage
  python -m ingestion.territory_portraits publish    # copy the approved ones into app/static/images/portraits/territories, point the candidates at them, add their credits
  python -m ingestion.territory_portraits apply      # only the last two steps (what the server runs after a publish: the picture files travel with the code)
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import time
import urllib.parse
import urllib.request
from pathlib import Path

from ingestion import portrait_pipeline as pp

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "data" / "territory_portraits"
STATIC = ROOT / "app" / "static" / "images" / "portraits" / "territories"
CREDITS = ROOT / "app" / "static" / "data" / "portrait_credits.json"
DB = ROOT / "data" / "election.db"
UA = "ElectionTerminal/1.0 (portrait staging; election results site)"
COMMONS = "https://commons.wikimedia.org/wiki/File:"

# name in the database -> (source, state abbr, author, licence, licence url, page where the picture is published).
# A source is a Commons file name, or a full URL for a portrait an election office or a campaign publishes itself (the owner allows official government and campaign portraits).
PD = "https://commons.wikimedia.org/wiki/Template:PD-USGov"
CAMPAIGN = "Published by the campaign on its official website as the candidate's portrait; no licence is stated"
OFFICE = "Published by the territory's election commission with its results; supplied by the campaign; no licence is stated"
SOURCES = {
    "Vicente Ada": ("https://www.adacalvo.com/sites/default/files/Tony-Ada.jpg", "GU", "Ada Calvo 2026 campaign", CAMPAIGN, "https://www.adacalvo.com/", "https://www.adacalvo.com/"),
    "Therese Terlaje": ("Therese_Terlaje_at_Indo_Pacific_Command.jpg", "GU", "Chief Petty Officer Shannon Smith (U.S. Navy)", "Public domain (U.S. government work)", PD, None),
    "Josh Tenorio": ("Lieutenant_Governor_of_Guam_Joshua_Franquez_Tenorio.jpg", "GU", "Government of Guam", "Public domain", PD, None),
    "Stacey Plaskett": ("Stacey_Plaskett_119th_Congress.jpg", "VI", "House Creative Services (U.S. House of Representatives)", "Public domain (U.S. government work)", PD, None),
    "Tregenza Roach": ("Tregenza_Roach.jpg", "VI", "Government of the United States Virgin Islands", "Public domain", PD, None),
    "Ralph Torres": ("Governor_Torres_official_portrait,_high_resolution.jpg", "MP", "Commonwealth of the Northern Mariana Islands", "Public domain", PD, None),
    "Lawrence Camacho": ("https://www.votecnmi.gov.mp/downloads/images/electionresults/Governor-Lt.Governor/camacho-dl-guerrero.png", "MP", "Camacho / Deleon Guerrero campaign, via the Commonwealth Election Commission", OFFICE,
                         "https://votecnmi.gov.mp/general-election-2026.php", "https://votecnmi.gov.mp/general-election-2026.php"),
}
# Not used (looked at and rejected): Joe S. San Agustin and Frank F. Blas Jr. (the only free pictures are event snapshots, one mid-speech), Blas Attao (the commission's picture is a 200 px thumbnail of two men),
# and the candidates with no portrait anywhere official (Frett-Gregory, Donastorg, Benta, Mosler's is a 2012 video still, James).
MODELS = {"Therese Terlaje": "isnet-general-use", "Josh Tenorio": "isnet-general-use"}      # the default human-segmentation model left a stray piece of background on these two
CROPS = {"Lawrence Camacho": (0, 0, 262, 420)}      # the commission's picture holds the ticket's two people; this keeps the candidate (left)
# Looked at, 2026-12-02: each is a posed portrait (official, studio or campaign headshot) with a clean cutout.
APPROVED: set[str] = {"Vicente Ada", "Therese Terlaje", "Josh Tenorio", "Stacey Plaskett", "Tregenza Roach", "Ralph Torres", "Lawrence Camacho"}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def download(file_name: str) -> bytes:
    url = file_name if file_name.startswith("http") else "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(file_name) + "?width=2000"
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36" if file_name.startswith("http") else UA})
    for wait in (0, 6, 20, 60):
        time.sleep(wait)
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read()
        except Exception as error:
            last = error
    raise RuntimeError(f"{file_name}: {last}")


def drop_specks(canvas):
    """Remove pieces of background the cutout left floating apart from the person: connected pieces under 5% of the biggest, found on the solid part (alpha > 100) and then
    on the faint part (alpha > 16, kept only where it touches the solid core within 2 px)."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage
    rgba = np.array(canvas)
    alpha = rgba[..., 3]
    labels, count = ndimage.label(alpha > 100)
    if count == 0:
        return canvas
    sizes = ndimage.sum(np.ones_like(labels), labels, index=range(1, count + 1))
    core = np.isin(labels, [i + 1 for i, size in enumerate(sizes) if size >= 0.05 * max(sizes)])
    near = ndimage.binary_dilation(core, iterations=2)
    rgba[..., 3] = np.where(near, alpha, 0)
    return Image.fromarray(rgba, "RGBA")


def stage(only: list[str] | None = None) -> None:
    (WORK / "stage").mkdir(parents=True, exist_ok=True)
    segmenters: dict[str, pp.Segmenter] = {}
    for name, (file_name, *_rest) in SOURCES.items():
        if only and name not in only:
            continue
        segmenter = segmenters.setdefault(MODELS.get(name, pp.DEFAULT_MODEL), pp.Segmenter(MODELS.get(name, pp.DEFAULT_MODEL)))
        path = WORK / f"{slug(name)}.source"
        if not path.exists():
            path.write_bytes(download(file_name))
            time.sleep(2)
        data = path.read_bytes()
        if name in CROPS:
            import io
            from PIL import Image
            buffer = io.BytesIO()
            Image.open(io.BytesIO(data)).convert("RGB").crop(CROPS[name]).save(buffer, format="PNG")
            data = buffer.getvalue()
        result = pp.process(data, segmenter=segmenter, stage=WORK / "stage", name=slug(name), min_long_edge=300)
        if result.image is not None:
            cleaned = drop_specks(result.image)
            cleaned.save(WORK / "stage" / f"{slug(name)}.png", format="PNG", optimize=True)
            pp.contact_sheet(cleaned).save(WORK / "stage" / f"{slug(name)}_preview.png")
        print(f"{name:22} {result.verdict:13} {result.issues}")


def publish() -> None:
    """Copy the approved staged cutouts into the static portrait folder, then apply them (below)."""
    STATIC.mkdir(parents=True, exist_ok=True)
    for name in sorted(APPROVED):
        staged = WORK / "stage" / f"{slug(name)}.png"
        if not staged.exists():
            raise SystemExit(f"{name}: not staged")
        (STATIC / f"{slug(name)}.png").write_bytes(staged.read_bytes())
    apply()


def apply() -> None:
    """Point the territory candidates at the published portraits and add their credits. Needs only the files in app/static (so it also runs on the server after a publish)."""
    credits = json.loads(CREDITS.read_text(encoding="utf-8"))
    have = {c["id"] for c in credits["credits"]}
    db = sqlite3.connect(DB, timeout=60)
    for name in sorted(APPROVED):
        file_name, state, author, licence, licence_url, page = SOURCES[name]
        if not (STATIC / f"{slug(name)}.png").exists():
            raise SystemExit(f"{name}: portrait file missing in {STATIC}")
        url = f"/static/images/portraits/territories/{slug(name)}.png"
        rows = db.execute("update candidates set photo_url=? where name=? and race_id in (select r.id from races r join offices o on o.id=r.office_id join states s on s.fips=o.state_fips where s.abbr=?)", (url, name, state)).rowcount
        credit_id = f"USA-{state}-Governor-{slug(name)}"
        if credit_id not in have:
            credits["credits"].append({"person": name, "id": credit_id, "author": author, "license": licence, "license_url": licence_url, "source_page": page or (COMMONS + urllib.parse.quote(file_name)),
                                       "modification": "Background alpha mask only; original photographic RGB preserved before crop and resize. No generative edits."})
        print(f"{name}: {rows} candidate rows -> {url}")
    db.commit()
    db.close()
    CREDITS.write_text(json.dumps(credits, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["stage", "publish", "apply"])
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    {"stage": lambda: stage(args.names), "publish": publish, "apply": apply}[args.command]()
