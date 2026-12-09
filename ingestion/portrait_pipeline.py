"""The one reusable portrait processing pipeline (improvements.txt, WORLD ELECTION PORTRAITS, section 5).

source bytes -> validated image -> (a transparent subject) -> head-and-shoulders framing on the program's 512x256 reference canvas -> canonical lossless RGBA PNG, plus review previews.

Design rules this module enforces:
  * No network, no database, no production directory. Inputs are bytes; outputs are returned in memory. Writing happens only when a caller passes an explicit staging directory (`stage`); with `stage=None`
    (the default and the true DRY RUN) nothing is written anywhere.
  * Content, not extension: the image is decoded and validated (size limits, EXIF orientation, colour mode); transparency is MEASURED (a PNG that is fully opaque is not a cutout).
  * An already genuinely transparent source is not segmented again. Otherwise a local segmentation mask is made with ONE lazily created session (rembg is optional and heavy: it is imported only here, only when
    a mask is needed, never at module import and never at app startup). The default model is u2net_human_seg (Apache-2.0 weights); the BRIA models the older scripts used carry non-commercial terms and are
    refused unless explicitly named. When segmentation is unavailable the result is a `needs_mask` verdict for the review queue, never an invented or unprocessed image.
  * Framing follows the U.S. reference (a 512x256 canvas whose central 256x256 square is what the circular, object-fit: cover display shows): head centred, shoulders anchored to the bottom edge, head scale and
    headroom matched, never stretched. Foreground bounds alone can include a body or a raised arm, so the subject is framed as head-and-shoulders (a width-proportional crop from the head down), and a
    reviewed per-person crop override (a source-pixel box) wins over the heuristic -- no face recognition is used.
  * Straight alpha: the cutout is defringed (edge colour pulled from the opaque interior) so it does not halo against dark or light party colours.
  * Every result carries a recipe version and the hashes needed to reuse it; unchanged source + recipe + override means nothing is reprocessed.
"""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

RECIPE_VERSION = "portrait-v2"          # v2 (2026-12-09): the head, found by a face detector, sets the framing, so no portrait shows a large torso beside a small head
CANVAS = (512, 256)
SAFE = 256                                  # the central square the circular display shows
MAX_BYTES = 40 * 1024 * 1024
MAX_PIXELS = 60_000_000
WORKING_EDGE = 1800                         # long-edge cap for the working copy
MIN_LONG_EDGE = 400                         # below this the subject cannot be framed at canvas scale without upscaling softness (a starting preference, see the plan)
PREFERRED_LONG_EDGE = 800
ALPHA_SUBJECT = 40
DEFAULT_MODEL = "u2net_human_seg"
REFUSED_MODELS = {"bria-rmbg"}              # non-commercial weights terms: never used implicitly
HEAD_FRACTION = 0.93                        # the head-and-shoulders block fills this share of the canvas height
SHOULDER_ASPECT = 0.95                      # block height as a fraction of the block's width when the subject is taller than head-and-shoulders


class PortraitRejected(Exception):
    """The source cannot be used (corrupt, oversized, too small ...); `reason` is for the review queue."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class SegmentationUnavailable(RuntimeError):
    """No local segmentation model could be loaded (rembg missing, weights unavailable offline): route the person to review with 'needs_mask'."""


@dataclass
class Result:
    verdict: str                              # "ok" | "needs_review" | "needs_mask" | "rejected"
    image: Image.Image | None = None          # the canonical RGBA canvas when produced
    issues: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    source_sha256: str = ""
    recipe_key: str = ""


# ---- decoding ---------------------------------------------------------------------------------------------------------------------------------------------------
def decode(data: bytes) -> tuple[Image.Image, str]:
    """(RGBA image with EXIF orientation applied, sha256 of the original bytes). Raises PortraitRejected."""
    if not data:
        raise PortraitRejected("empty file")
    if len(data) > MAX_BYTES:
        raise PortraitRejected(f"larger than {MAX_BYTES} bytes")
    digest = hashlib.sha256(data).hexdigest()
    try:
        probe = Image.open(io.BytesIO(data))
        width, height = probe.size
        if width * height > MAX_PIXELS:
            raise PortraitRejected(f"{width}x{height} exceeds the pixel limit")
        probe = Image.open(io.BytesIO(data))
        probe.load()
        image = ImageOps.exif_transpose(probe)
    except PortraitRejected:
        raise
    except Exception as exc:
        raise PortraitRejected(f"undecodable image ({type(exc).__name__})") from exc
    return image.convert("RGBA"), digest


def alpha_profile(image: Image.Image) -> dict:
    """Measured transparency of an RGBA image: share of clear/solid pixels and how many corners are clear. A fully opaque 'RGBA' is not a cutout."""
    alpha = np.asarray(image.getchannel("A"))
    total = alpha.size
    h, w = alpha.shape
    corners = [alpha[0, 0], alpha[0, w - 1], alpha[h - 1, 0], alpha[h - 1, w - 1]]
    return {"clear": float((alpha < 16).sum() / total), "solid": float((alpha > 200).sum() / total), "clear_corners": int(sum(c < 16 for c in corners))}


def is_true_cutout(image: Image.Image) -> bool:
    p = alpha_profile(image)
    return p["clear"] >= 0.08 and p["solid"] > 0.05 and p["clear_corners"] >= 3


# ---- segmentation (lazy, one session) -----------------------------------------------------------------------------------------------------------------------------
class Segmenter:
    """Holds ONE model session for a worker, created on first use (never at import)."""

    def __init__(self, model: str = DEFAULT_MODEL):
        if model in REFUSED_MODELS:
            raise SegmentationUnavailable(f"{model} has non-commercial weights terms; choose a model with verified terms")
        self.model = model
        self._session = None

    def _load(self):
        if self._session is None:
            try:
                from rembg import new_session

                self._session = new_session(self.model)
            except Exception as exc:
                raise SegmentationUnavailable(f"{type(exc).__name__}: {exc}") from exc
        return self._session

    def cutout(self, image: Image.Image) -> Image.Image:
        try:
            from rembg import remove
        except Exception as exc:
            raise SegmentationUnavailable(f"rembg is not installed ({exc})") from exc
        return remove(image.convert("RGBA"), session=self._load()).convert("RGBA")


# ---- framing ------------------------------------------------------------------------------------------------------------------------------------------------------
def subject_box(image: Image.Image) -> tuple[int, int, int, int] | None:
    """Bounding box of the subject's solid pixels (specks ignored via a row/column coverage threshold)."""
    alpha = np.asarray(image.getchannel("A")) > ALPHA_SUBJECT
    if not alpha.any():
        return None
    rows = alpha.sum(axis=1)
    cols = alpha.sum(axis=0)
    ys = np.where(rows >= max(2, int(0.004 * alpha.shape[1])))[0]
    xs = np.where(cols >= max(2, int(0.004 * alpha.shape[0])))[0]
    if len(ys) == 0 or len(xs) == 0:
        return None
    return int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1


def head_and_shoulders_box(image: Image.Image, override: tuple[int, int, int, int] | None = None) -> tuple[int, int, int, int] | None:
    """The source box to frame: a reviewed override, else the subject box cut down to head-and-shoulders (the top of the figure, as tall as the shoulders are wide) when the figure is taller than that."""
    if override:
        return override
    box = subject_box(image)
    if box is None:
        return None
    x0, y0, x1, y1 = box
    width = x1 - x0
    limit = int(width * SHOULDER_ASPECT)
    if (y1 - y0) > limit * 1.25:                                  # a body or long torso: keep the head and shoulders only
        y1 = y0 + limit
    return _by_head((x0, y0, x1, y1), image)


def _by_head(box: tuple[int, int, int, int], image: Image.Image) -> tuple[int, int, int, int]:
    """Cuts the box down so the head is about half the framed figure's height and centres it on the head (owner, 2026-12-09: no large torso beside a small head). Where no face is found the box stays as it was."""
    from ingestion import portrait_framing

    geom = portrait_framing.geometry(image)
    if geom is None or not geom.found_face or geom.share >= portrait_framing.LOOSE_BELOW:
        return box
    x0, y0, x1, y1 = box
    keep = int(round(geom.head_h / portrait_framing.HEAD_SHARE))
    new_y1 = min(y1, geom.top + keep)
    half = int(round(keep * CANVAS[0] / (CANVAS[1] * HEAD_FRACTION) * 0.45))
    cx = int(round(geom.head_cx))
    return max(x0, cx - half), y0, min(x1, cx + half), new_y1


def defringe(image: Image.Image, radius: int = 3) -> Image.Image:
    """Pulls the colour of soft-edge pixels from the opaque interior so a light or dark original backdrop does not leave a halo around the subject."""
    rgba = np.asarray(image).astype(np.float32)
    alpha = rgba[..., 3] / 255.0
    rgb = rgba[..., :3]
    pm = Image.fromarray((rgb * alpha[..., None]).astype(np.uint8))
    blurred = np.asarray(pm.filter(ImageFilter.GaussianBlur(radius))).astype(np.float32)
    weight = np.asarray(Image.fromarray((alpha * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(radius))).astype(np.float32) / 255.0
    filled = np.where(weight[..., None] > 1e-3, blurred / np.maximum(weight[..., None], 1e-3), rgb)
    soft = (alpha < 0.98)[..., None]
    out = np.where(soft, np.clip(filled, 0, 255), rgb)
    return Image.fromarray(np.dstack([out.astype(np.uint8), rgba[..., 3].astype(np.uint8)]), "RGBA")


def frame(image: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """Places the boxed head-and-shoulders on the 512x256 canvas: centred horizontally, bottom-anchored, scaled proportionally (never stretched) so the block fills HEAD_FRACTION of the height."""
    x0, y0, x1, y1 = box
    crop = image.crop((x0, y0, x1, y1))
    cw, ch = crop.size
    scale = min(CANVAS[1] * HEAD_FRACTION / ch, CANVAS[0] * 0.9 / cw)          # fill the height, but never wider than the canvas (a wide group would otherwise overflow)
    new_size = (max(1, round(cw * scale)), max(1, round(ch * scale)))
    resized = crop.resize(new_size, Image.LANCZOS)
    canvas = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
    canvas.alpha_composite(resized, ((CANVAS[0] - new_size[0]) // 2, CANVAS[1] - new_size[1]))
    return canvas


def validate_framing(canvas: Image.Image) -> list[str]:
    """Issues with the finished canvas, judged on the central safe square the display actually shows."""
    issues: list[str] = []
    alpha = np.asarray(canvas.getchannel("A")) > ALPHA_SUBJECT
    if not alpha.any():
        return ["empty subject"]
    h, w = alpha.shape
    left = (w - SAFE) // 2
    square = alpha[:, left:left + SAFE]
    ys, xs = np.where(alpha)
    if ys.min() <= 1:
        issues.append("head touches the top edge (clipped)")
    inside = square.sum() / max(1, alpha.sum())
    if inside < 0.78:
        issues.append(f"only {inside:.0%} of the subject is inside the circular safe square")
    cx = (xs.min() + xs.max()) / 2
    if abs(cx - w / 2) > 0.1 * w:
        issues.append("subject is off-centre")
    if (xs.max() - xs.min()) < 0.18 * w:
        issues.append("subject is too small in the frame")
    clear = 1 - alpha.sum() / alpha.size
    if clear < 0.1:
        issues.append("almost no transparent background (a surviving opaque backdrop?)")
    issues.extend(stray_fragment_issues(canvas))
    return issues


def stray_fragment_issues(canvas: Image.Image) -> list[str]:
    """A surviving piece of the original backdrop (a flag, a curtain, a second head) shows up as disconnected fragments and a haze of half-transparent pixels. Calibrated on the existing cutouts:
    300 sampled legacy files all have ONE connected subject (>= 99.87% of the solid pixels) and at most 6.6% semi-transparent pixels; a rejected U.S. portrait had 23 fragments and 52% haze."""
    from scipy import ndimage

    a = np.asarray(canvas.getchannel("A"))
    solid = a > 32
    if not solid.any():
        return []
    labels, count = ndimage.label(solid)
    sizes = ndimage.sum(solid, labels, range(1, count + 1))
    issues = []
    if sizes.max() / sizes.sum() < 0.985 or sizes.sum() - sizes.max() > 150:
        issues.append(f"{count - 1} disconnected fragment(s) beside the subject ({int(sizes.sum() - sizes.max())} px): a surviving backdrop patch?")
    haze = ((a > 12) & (a < 220)).sum() / solid.sum()
    if haze > 0.12:
        issues.append(f"{haze:.0%} of the subject is half-transparent (a surviving backdrop patch?)")
    return issues


def recipe_key(source_sha: str, override: tuple[int, int, int, int] | None, model: str = DEFAULT_MODEL) -> str:
    """Identical source + recipe + override + model => identical result: callers skip reprocessing when this is unchanged."""
    return hashlib.sha256(f"{RECIPE_VERSION}|{source_sha}|{override}|{model}".encode()).hexdigest()


# ---- the pipeline ----------------------------------------------------------------------------------------------------------------------------------------------------
def process(data: bytes, *, segmenter: Segmenter | None = None, override: tuple[int, int, int, int] | None = None, stage: Path | None = None, name: str = "portrait", min_long_edge: int = MIN_LONG_EDGE) -> Result:
    """Runs one source through the pipeline. `stage` (a temp/staging directory) is the ONLY place anything is written; None is a true dry run."""
    try:
        image, sha = decode(data)
    except PortraitRejected as exc:
        return Result("rejected", issues=[exc.reason])
    key = recipe_key(sha, override, segmenter.model if segmenter else DEFAULT_MODEL)
    width, height = image.size
    if override is None and max(width, height) > WORKING_EDGE:
        # work on a bounded copy: segmentation cost grows with pixels and a canvas of 512x256 needs far less than a 5000 px original (overrides are in source pixels, so they keep the full size)
        scale = WORKING_EDGE / max(width, height)
        image = image.resize((round(width * scale), round(height * scale)), Image.LANCZOS)
    metrics = {"source_width": width, "source_height": height, "long_edge": max(width, height)}
    issues: list[str] = []
    if max(width, height) < min_long_edge:
        return Result("rejected", issues=[f"source is {width}x{height}: below {min_long_edge}px on the long edge"], metrics=metrics, source_sha256=sha, recipe_key=key)
    if max(width, height) < PREFERRED_LONG_EDGE:
        issues.append(f"source long edge {max(width, height)}px is below the preferred {PREFERRED_LONG_EDGE}px")
    if is_true_cutout(image):
        cut, metrics["segmentation"] = image, "source already transparent"
    else:
        if segmenter is None:
            return Result("needs_mask", issues=issues + ["opaque source and no segmentation session supplied"], metrics=metrics, source_sha256=sha, recipe_key=key)
        try:
            cut = segmenter.cutout(image)
        except SegmentationUnavailable as exc:
            return Result("needs_mask", issues=issues + [f"segmentation unavailable: {exc}"], metrics=metrics, source_sha256=sha, recipe_key=key)
        metrics["segmentation"] = segmenter.model
    box = head_and_shoulders_box(cut, override)
    if box is None:
        return Result("needs_review", issues=issues + ["no subject found after segmentation"], metrics=metrics, source_sha256=sha, recipe_key=key)
    canvas = frame(defringe(cut), box)
    from ingestion import portrait_framing

    canvas = portrait_framing.centre(canvas) or canvas                    # the face on the centre line, as the circular display is centred on it (owner, 2026-12-09)
    issues += validate_framing(canvas)
    metrics.update({"width": canvas.width, "height": canvas.height, "subject_box": list(box)})
    verdict = "ok" if not [i for i in issues if not i.startswith("source long edge")] else "needs_review"
    result = Result(verdict, canvas, issues, metrics, sha, key)
    if stage is not None:
        stage.mkdir(parents=True, exist_ok=True)
        canvas.save(stage / f"{name}.png", format="PNG", optimize=True)
        contact_sheet(canvas).save(stage / f"{name}_preview.png")
    return result


# ---- review previews -----------------------------------------------------------------------------------------------------------------------------------------------
def circle_preview(canvas: Image.Image, color: str, size: int) -> Image.Image:
    """The existing display: the cutout over the party colour in a circle, object-fit: cover (the central square of the canvas)."""
    left = (canvas.width - SAFE) // 2
    square = canvas.crop((left, 0, left + SAFE, SAFE)).resize((size, size), Image.LANCZOS)
    base = Image.new("RGBA", (size, size), color)
    base.alpha_composite(square)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    return out


def contact_sheet(canvas: Image.Image, colors: tuple[str, ...] = ("#0038B8", "#DC241F", "#159957", "#FFB000", "#8A8A8A")) -> Image.Image:
    """A maintainers' preview (an implementation artifact, not an end-user gallery): the full canvas on white and black, then circle crops at sidebar (96), tooltip (48) and poll (40) sizes on several party colours."""
    sheet = Image.new("RGBA", (CANVAS[0] * 2 + 30, CANVAS[1] + 60 + 3 * 100), (240, 240, 240, 255))
    for i, bg in enumerate(("white", "black")):
        tile = Image.new("RGBA", CANVAS, bg)
        tile.alpha_composite(canvas)
        sheet.paste(tile, (10 + i * (CANVAS[0] + 10), 10))
    y = CANVAS[1] + 30
    for size in (96, 48, 40):
        x = 10
        for color in colors:
            sheet.alpha_composite(circle_preview(canvas, color, size), (x, y))
            x += size + 12
        y += size + 8
    return sheet
