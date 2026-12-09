"""How much of a portrait is head, and a way to frame every portrait the same way (owner, 2026-12-09: no portrait with a large torso beside a small head).

The rule is the head's, not the shoulders': the head (hair or hat to chin; the chin is found by OpenCV's frontal-face *detector*, which only locates a face and never says whose it is --
identity still comes from Wikidata) fills HEAD_SHARE of the figure's height,
the figure is cut off at that height (just below the chest) and the head sits in the middle of the canvas. A portrait that is already tight (nothing but a head, or a head with
a sliver of shoulders) is left as it is.

    python -m ingestion.portrait_framing survey [DIR ...]        # head share of every portrait, the loosest first (read only)
    python -m ingestion.portrait_framing reframe [--apply] DIR ...   # rewrite the loose ones in place (dry run without --apply); backs the old files up first
    python -m ingestion.portrait_framing centre [--apply] DIR ...    # slide each portrait sideways so its face is on the centre line (nothing is resized)
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

CANVAS = (512, 256)
FILL = 0.93                      # the framed figure's height as a share of the canvas height (same as portrait_pipeline.HEAD_FRACTION)
HEAD_SHARE = 0.50                # the head (hair to chin, with a little neck) as a share of the framed figure's height
LOOSE_BELOW = 0.50
ALPHA = 40
FACE_CHIN = 0.12                 # a detected face box ends a little above the chin: this share of its height is added below it
SHOULDERS = 1.45                 # the silhouette is wider than this many head widths: the shoulders have begun


@dataclass
class Geometry:
    top: int          # first row of the figure
    bottom: int       # last row of the figure (exclusive)
    head_h: int       # hair to where the shoulders begin
    head_cx: float    # horizontal centre of the head
    head_w: int       # widest the head gets
    share: float      # head_h / figure height
    found_face: bool = True   # False: no face was found, the head was guessed from the silhouette (never reframed)


def _widths(alpha: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    solid = alpha > ALPHA
    cols = np.arange(alpha.shape[1])
    count = solid.sum(axis=1)
    left = np.where(count > 0, np.where(solid, cols, alpha.shape[1]).min(axis=1), 0)
    right = np.where(count > 0, np.where(solid, cols, -1).max(axis=1), 0)
    return count, left, right


_CASCADE = None


def _face(image: Image.Image, top: int, bottom: int) -> tuple[float, int] | None:
    """(horizontal centre, chin row) of the largest face in the upper part of the figure, or None."""
    global _CASCADE
    if _CASCADE is None:
        _CASCADE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    flat = Image.new("RGB", image.size, (128, 128, 128))
    flat.paste(image, mask=image.getchannel("A"))
    grey = cv2.cvtColor(np.asarray(flat), cv2.COLOR_RGB2GRAY)
    minimum = max(24, int((bottom - top) * 0.10))
    faces = _CASCADE.detectMultiScale(grey, scaleFactor=1.08, minNeighbors=6, minSize=(minimum, minimum))
    faces = [f for f in faces if f[1] < top + 0.65 * (bottom - top)]
    if not len(faces):
        return None
    x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
    return x + w / 2, int(y + h * (1 + FACE_CHIN))


def geometry(image: Image.Image) -> Geometry | None:
    """Where the head is on a cut-out (transparent background) portrait; None when there is no figure."""
    alpha = np.asarray(image.getchannel("A"))
    count, left, right = _widths(alpha)
    rows = np.where(count >= max(2, int(0.004 * alpha.shape[1])))[0]
    if len(rows) == 0:
        return None
    top, bottom = int(rows[0]), int(rows[-1]) + 1
    height = bottom - top
    span = (right - left + 1) * (count > 0)
    smooth = np.convolve(span.astype(float), np.ones(5) / 5, mode="same")
    # The head is the widest part of the first fifth of the figure; the shoulders are where the width passes SHOULDERS times that, below it.
    probe = smooth[top:top + max(3, height // 5)]
    head_w = int(probe.max())
    head_row = top + int(probe.argmax())
    below = np.where(smooth[head_row:bottom] > SHOULDERS * head_w)[0]
    shoulder_row = head_row + int(below[0]) if len(below) else bottom
    head_h = max(1, min(shoulder_row, bottom) - top)
    face = _face(image, top, bottom)
    if face:
        chin = min(bottom, face[1])
        return Geometry(top, bottom, max(1, chin - top), face[0], head_w, max(1, chin - top) / height)
    band = slice(top, min(bottom, top + max(2, int(head_h * 0.7))))
    centre = float(np.mean((left[band] + right[band]) / 2))
    return Geometry(top, bottom, head_h, centre, head_w, head_h / height, found_face=False)


def reframe(image: Image.Image, geom: Geometry | None = None) -> Image.Image | None:
    """The portrait with the head at HEAD_SHARE of the figure, the figure FILL of the canvas high, bottom-anchored and centred on the head. None when it is not loose."""
    image = image.convert("RGBA")
    geom = geom or geometry(image)
    if geom is None or not geom.found_face or geom.share >= LOOSE_BELOW:
        return None
    # Head height here is hair to the start of the shoulders; the chin is a little above that, so the share below is of the head + neck, as measured.
    keep = int(round(geom.head_h / HEAD_SHARE))
    keep = min(keep, geom.bottom - geom.top)
    box_h = keep
    box_w = min(image.width, int(box_h * CANVAS[0] / (CANVAS[1] * FILL) * 0.9))          # as wide as the canvas would show at that scale
    x0 = int(round(geom.head_cx - box_w / 2))
    x0 = max(0, min(x0, image.width - box_w))
    crop = image.crop((x0, geom.top, x0 + box_w, geom.top + box_h))
    scale = CANVAS[1] * FILL / crop.height
    new = (max(1, round(crop.width * scale)), max(1, round(crop.height * scale)))
    resized = crop.resize(new, Image.LANCZOS)
    canvas = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
    # centre on the head: the crop is centred on it already unless the figure ran out of room at an edge
    canvas.alpha_composite(resized, (max(0, (CANVAS[0] - new[0]) // 2), CANVAS[1] - new[1]))
    return canvas


def centre(image: Image.Image, geom: Geometry | None = None, tolerance: int = 3) -> Image.Image | None:
    """The portrait slid sideways so the face is on the canvas's vertical centre line (owner, 2026-12-09: every face centred). Nothing is resized; the slide stops short rather than push the
    figure off the canvas. None when the face is already within `tolerance` pixels of the centre or no face was found."""
    image = image.convert("RGBA")
    geom = geom or geometry(image)
    if geom is None or not geom.found_face:
        return None
    shift = int(round(image.width / 2 - geom.head_cx))
    solid = np.where((np.asarray(image.getchannel("A")) > ALPHA).any(axis=0))[0]
    if len(solid):
        shift = max(-int(solid[0]), min(shift, image.width - 1 - int(solid[-1])))     # keep every solid column on the canvas
    if abs(shift) <= tolerance:
        return None
    out = Image.new("RGBA", image.size, (0, 0, 0, 0))
    out.alpha_composite(image, (shift, 0)) if shift >= 0 else out.alpha_composite(image.crop((-shift, 0, image.width, image.height)), (0, 0))
    return out


def _files(dirs: list[str]) -> list[Path]:
    out = []
    for d in dirs:
        p = Path(d)
        out += sorted(p.glob("*.png")) if p.is_dir() else [p]
    return [f for f in out if "placeholder" not in f.name]


def survey(dirs: list[str]) -> list[tuple[float, Path]]:
    rows = []
    for f in _files(dirs):
        try:
            g = geometry(Image.open(f).convert("RGBA"))
        except Exception as exc:                       # noqa: BLE001 - a file that cannot be read is reported, not fatal
            print("unreadable", f, exc, file=sys.stderr)
            continue
        if g:
            rows.append((g.share, f))
    return sorted(rows)


def centre_all(dirs: list[str], apply: bool, backup_dir: str) -> None:
    changed = []
    for f in _files(dirs):
        try:
            out = centre(Image.open(f))
        except Exception as exc:                       # noqa: BLE001 - a file that cannot be read is reported, not fatal
            print("unreadable", f, exc, file=sys.stderr)
            continue
        if out is None:
            continue
        changed.append(str(f))
        if apply:
            backup = Path(backup_dir) / f
            backup.parent.mkdir(parents=True, exist_ok=True)
            if not backup.exists():
                shutil.copyfile(f, backup)
            out.save(f, format="PNG", optimize=True)
    print(f"{'centred' if apply else 'would centre'} {len(changed)} portraits")
    if apply:
        (Path(backup_dir) / "centred.json").write_text(json.dumps(changed, indent=1), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["survey", "reframe", "centre"])
    parser.add_argument("dirs", nargs="*", default=["app/static/images/portraits"])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", default="data/portrait_framing_backup")
    args = parser.parse_args()
    if args.command == "centre":
        return centre_all(args.dirs, args.apply, args.backup)
    rows = survey(args.dirs)
    loose = [(s, f) for s, f in rows if s < LOOSE_BELOW]
    print(f"{len(rows)} portraits, {len(loose)} loose (head under {LOOSE_BELOW:.0%} of the figure)")
    if args.command == "survey":
        for share, f in loose[:60]:
            print(f"{share:.2f} {f}")
        return
    changed = []
    for share, f in loose:
        out = reframe(Image.open(f))
        if out is None:
            continue
        changed.append(str(f))
        if args.apply:
            backup = Path(args.backup) / f.relative_to(Path.cwd()) if f.is_absolute() else Path(args.backup) / f
            backup.parent.mkdir(parents=True, exist_ok=True)
            if not backup.exists():
                shutil.copyfile(f, backup)
            out.save(f, format="PNG", optimize=True)
    print(f"{'rewrote' if args.apply else 'would rewrite'} {len(changed)} portraits")
    if args.apply:
        Path(args.backup).mkdir(parents=True, exist_ok=True)
        (Path(args.backup) / "changed.json").write_text(json.dumps(changed, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
