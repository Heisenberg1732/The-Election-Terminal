"""Roster-wide U.S. portrait inventory and reviewed, photographic studio backfill.

No online photograph is assumed reusable just because it is accessible. This
adapter uses the documented public-domain congressional photo collection; other
government/campaign sources need individual evidence in the review queue.
Official military portraits are eligible with their own verified reuse evidence.
Prefer the newest suitable real portrait across offices and service roles;
posed outdoors is acceptable with consistent facial lighting. Never generate
faces or relight them. Center the head silhouette, not a turned eye midpoint.
Discovery covers every U.S. candidate, including state legislators. It never
publishes from a name match or an unreviewed image alone.

python -m ingestion.us_studio_portraits discover
python -m ingestion.us_studio_portraits fetch
python -m ingestion.us_studio_portraits prepare
python -m ingestion.us_studio_portraits reframe
python -m ingestion.us_studio_portraits publish

Review sources.json and source_sheets before prepare; approve exact source hashes
in approvals.json. Review transparent cutouts before publish; approve derivative
hashes in cutout_approvals.json. No generative image API is used.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
import re

from PIL import Image, ImageChops, ImageDraw, ImageOps, PngImagePlugin
import yaml

from ingestion import portrait_manifest as pm, portrait_pipeline as pp
from ingestion.us_portrait_backfill import clean_name, fold, label_matches, party_family, lower_priority, tokens

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "data/us_studio_portraits"
DB = ROOT / "data/election.db"
STATIC = ROOT / "app/static"
PERMISSIONS = "https://github.com/unitedstates/images#public-domain"
DATASET = "https://github.com/unitedstates/congress-legislators"
SKIP = {"BALLOT_MEASURE"}


def read(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def photo_recency(value) -> tuple[int, int, int] | None:
    """Compare documented photo dates; keep unknown month/day at zero."""
    value = str(value or "")
    # Commons sometimes lists an upload date followed by the actual EXIF
    # capture date. Prefer the explicitly identified photographic date.
    exif = re.search(r"\(([^()]*)according to Exif data\)", value, re.I)
    if exif:
        value = exif[1].strip(" ,\u00a0")
    elif re.search(r"\bupload(?:ed)?\b|\bfile modification\b|\b(?:before|after)\s+(?:19|20)\d{2}\b", value, re.I):
        return None
    year = re.search(r"\b((?:19|20)\d{2})\b", value)
    if not year:
        return None
    iso = re.search(r"\b((?:19|20)\d{2})[-:](\d{1,2})[-:](\d{1,2})\b", value)
    months = "january february march april may june july august september october november december".split()
    words = re.search(r"\b(\d{1,2})\s+(" + "|".join(months) + r")\s+((?:19|20)\d{2})\b", value, re.I)
    month_first = re.search(r"\b(" + "|".join(months) + r")\s+(\d{1,2}),?\s+((?:19|20)\d{2})\b", value, re.I)
    parts = (tuple(map(int, iso.groups())) if iso else
             (int(words[3]), months.index(words[2].lower()) + 1, int(words[1])) if words else
             (int(month_first[3]), months.index(month_first[1].lower()) + 1, int(month_first[2])) if month_first else None)
    if parts:
        try:
            date(*parts)
            return parts
        except ValueError:
            pass
    return int(year[1]), 0, 0


def photo_year(value) -> int | None:
    """Use photographic dates, never a file's download timestamp."""
    parts = photo_recency(value)
    return parts[0] if parts else None


def save_framed(image: Image.Image, path: Path, source: dict) -> None:
    """Keep the photo's source and reuse terms with the downloadable PNG."""
    metadata = PngImagePlugin.PngInfo()
    rights = source.get("rights", {})
    for key, value in {"Author": rights.get("author"), "License": rights.get("license"),
                       "License URL": rights.get("license_url"), "Source": source.get("source_page"),
                       "Modifications": "Background alpha mask removed; original photographic RGB preserved before cropping and resizing. No generative edits."}.items():
        if value:
            metadata.add_text(key, str(value))
    profile = image.info.get("icc_profile")
    source_id = source.get("id")
    if source_id:
        original_path = WORK / "sources" / (source_id + ".jpg")
        if original_path.is_file():
            with Image.open(original_path) as original:
                if original.mode in {"RGB", "RGBA"}:
                    profile = original.info.get("icc_profile")
    # Preserve the interpretation of the original RGB samples. Dropping an
    # Adobe RGB/P3/camera profile changes displayed colors without changing RGB.
    image.save(path, pnginfo=metadata, icc_profile=profile)


def studio_issues(image: Image.Image) -> list[str]:
    """A portrait must retain a connected-looking neck/shoulder band."""
    import numpy as np
    issues = pp.validate_framing(image)
    alpha = np.asarray(image.getchannel("A"))
    if ((alpha[236:256, 128:384] > 40).any(axis=0)).mean() < .18:
        issues.append("Neck/shoulders missing from the bottom of the portrait")
    return issues


def protect_face_foreground(image: Image.Image, landmarks: list) -> Image.Image:
    """Restore opacity of existing face pixels; never change photographic RGB."""
    if len(landmarks or []) != 5:
        return image
    import cv2
    import numpy as np
    alpha = np.array(image.getchannel("A"), copy=True)
    points = np.rint(landmarks).astype(np.int32)
    cv2.fillConvexPoly(alpha, cv2.convexHull(points), 255)
    radius = max(2, round(float(np.linalg.norm(points[0] - points[1])) * .10))
    for x, y in points:
        cv2.circle(alpha, (int(x), int(y)), radius, 255, -1)
    protected = image.copy()
    protected.putalpha(Image.fromarray(alpha))
    return protected


def face_alpha_issues(image: Image.Image, landmarks: list) -> list[str]:
    """Do not allow background masks to punch holes in eyes, nose or mouth."""
    if len(landmarks or []) != 5:
        return []
    import numpy as np
    points = np.rint(landmarks).astype(np.int32)
    radius = max(2, round(float(np.linalg.norm(points[0] - points[1])) * .06))
    alpha = np.asarray(image.getchannel("A"))
    for x, y in points:
        patch = alpha[max(0, y-radius):min(image.height, y+radius+1), max(0, x-radius):min(image.width, x+radius+1)]
        if not patch.size or (patch >= 240).mean() < .98:
            return ["A facial feature became transparent; review the background mask"]
    return []


def candidate_rows(db: Path = DB) -> list[dict]:
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(r) for r in connection.execute(
            "select c.id,c.name,c.party,c.photo_url,c.incumbent,c.withdrawn,s.abbr as state,"
            "o.type as office,o.district,r.election_date from candidates c "
            "join races r on r.id=c.race_id join offices o on o.id=r.office_id "
            "join states s on s.fips=o.state_fips where o.type!='BALLOT_MEASURE'"
        )]


def recent_terms(member: dict) -> list[dict]:
    return [t for t in member.get("terms", []) if str(t.get("end", "")) >= "2000-01-01"]


def publication_rows(group: dict, fec_ids: dict[int, str]) -> list[dict]:
    """An exact federal ID can bridge retired officials; other office changes need review."""
    approved_ids = set(group["approval"].get("identity_candidate_ids", []))
    member = group.get("member", {})
    known_fec = member.get("id", {}).get("fec", [])
    known_fec = set(known_fec if isinstance(known_fec, list) else [known_fec])
    result = []
    for row in group["rows"]:
        if row["id"] in approved_ids:
            result.append(row)
            continue
        if member.get("terms"):
            last = tokens(member["name"]["last"])[-1]
            if not matching_members(row, {(row["state"], last): [member]}):
                continue
        direct = row["identity_status"] == "direct_current_office_match"
        federal_id = (row["office"] in {"HOUSE", "HOUSE_SPECIAL", "SENATE", "SENATE_SPECIAL"}
                      and fec_ids.get(row["id"]) in known_fec)
        if direct or federal_id:
            result.append({**row, "fec_identity_confirmed": federal_id})
    return result


def matching_members(row: dict, index: dict) -> list[dict]:
    name_tokens = tokens(clean_name(row["name"]))
    if len(name_tokens) < 2:
        return []
    passing = []
    for member in index.get((row["state"], name_tokens[-1]), []):
        n = member["name"]
        row_suffix = re.search(r"\b(jr|sr|ii|iii|iv)\.?\s*(?:\([^)]*\))?$", row["name"], re.I)
        member_suffix = re.search(r"\b(jr|sr|ii|iii|iv)\.?$", n.get("suffix") or n.get("official_full", ""), re.I)
        if row_suffix and (not member_suffix or row_suffix[1].lower() != member_suffix[1].lower()):
            continue
        aliases = [n.get("official_full", ""), " ".join(filter(None, [n.get("first"), n.get("middle"), n.get("last")]))]
        if n.get("nickname"):
            aliases.append(n["nickname"] + " " + n["last"])
        if not any(label_matches(alias, [clean_name(row["name"])]) for alias in aliases if alias):
            continue
        # A middle name or initial that conflicts must never be ignored.
        full = tokens(" ".join(filter(None, [n.get("first"), n.get("middle"), n.get("last")])))
        if len(name_tokens) > 2 and len(full) > 2 and not (name_tokens[1].startswith(full[1]) or full[1].startswith(name_tokens[1])):
            continue
        terms = [t for t in recent_terms(member) if t["state"] == row["state"]]
        family = party_family(row["party"])
        if family != "OTHER":
            if not any(party_family(t.get("party")) == family for t in terms):
                continue
        elif fold(row["party"] or "") in {"ind", "independent", "unaffiliated", "npa"}:
            if not any(fold(t.get("party", "")) in {"ind", "independent", "unaffiliated"} for t in terms):
                continue
        else:
            # A minor/fusion party label is not evidence that its candidate is
            # the major-party officeholder with the same name.
            continue
        passing.append(member)
    return passing


def discover() -> None:
    members = []
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    for file in ["legislators-current.yaml", "legislators-historical.yaml"]:
        members.extend(yaml.load((WORK / "sources" / file).read_text(encoding="utf-8"), Loader=loader))
    index = defaultdict(list)
    for member in members:
        if member.get("bio", {}).get("birthday", "1900") < "1927":
            continue
        surname = tokens(member["name"]["last"])[-1]
        for state in {t["state"] for t in recent_terms(member)}:
            index[(state, surname)].append(member)
    groups = {}
    queue = []
    rows = candidate_rows()
    for row in rows:
        if len(tokens(clean_name(row["name"]))) < 2 or any(x in fold(row["name"]) for x in ["write-in", "write in", "scattering", "uncommitted"]):
            continue
        candidates = matching_members(row, index)
        if len(candidates) != 1:
            queue.append({**row, "status": "ambiguous_identity" if candidates else "needs_government_or_campaign_source",
                          "leads": [m["id"]["bioguide"] for m in candidates],
                          "query": clean_name(row["name"]) + " " + row["state"] + " official portrait press kit"})
            continue
        member = candidates[0]
        bid = member["id"]["bioguide"]
        terms = [t for t in recent_terms(member) if t["state"] == row["state"]]
        office = "rep" if row["office"] in {"HOUSE", "HOUSE_SPECIAL"} else "sen" if row["office"] in {"SENATE", "SENATE_SPECIAL"} else None
        # A direct same-office match has strong geographic evidence. Changes of
        # office and former members stay queued for an additional biography check.
        direct = any(t["type"] == office and (office != "rep" or str(t.get("district", "0")).lstrip("0") == str(row["district"] or "0").lstrip("0")) for t in terms)
        is_current = str(terms[-1]["end"]) >= "2026-01-01"
        g = groups.setdefault(bid, {"id": bid, "name": member["name"].get("official_full") or member["name"]["first"] + " " + member["name"]["last"],
                                   "member": member, "rows": [], "source_url": f"https://raw.githubusercontent.com/unitedstates/images/gh-pages/congress/original/{bid}.jpg",
                                   "source_page": f"https://bioguide.congress.gov/search/bio/{bid}",
                                   "rights": {"license": "Public domain", "author": "U.S. Congress / Government Publishing Office (collection)", "license_url": PERMISSIONS}})
        g["rows"].append({**row, "identity_status": "direct_current_office_match" if direct and is_current else "biography_review_required"})
    write(WORK / "roster.json", rows)
    write(WORK / "congress_matches.json", list(groups.values()))
    write(WORK / "research_queue.json", queue)
    summary = {"candidate_records": len(rows), "distinct_state_name_pairs": len({(r['state'],clean_name(r['name'])) for r in rows}),
               "matched_people": len(groups), "matched_candidate_records": sum(len(g["rows"]) for g in groups.values()),
               "remaining_records": len(queue), "remaining_by_state": dict(Counter(r["state"] for r in queue)),
               "note": "A research queue entry is not proof that a portrait does not exist. It requires a further official-source/permission search."}
    write(WORK / "coverage.json", summary)
    print(json.dumps(summary), flush=True)


def fetch_one(group: dict) -> dict:
    path = WORK / "sources" / (group["id"] + ".jpg")
    if not path.exists():
        temporary = path.with_suffix(".download")
        errors = []
        urls = [group["source_url"], f"https://unitedstates.github.io/images/congress/original/{group['id']}.jpg",
                f"https://cdn.jsdelivr.net/gh/unitedstates/images@gh-pages/congress/original/{group['id']}.jpg"]
        downloaded_url = None
        for attempt in range(4):
            url = urls[attempt % len(urls)]
            r = subprocess.run(["curl.exe", "--silent", "--show-error", "--fail", "--location", "--http1.1", "--connect-timeout", "5", "--max-time", "15", "--output", str(temporary), url], capture_output=True)
            if not r.returncode:
                downloaded_url = url
                break
            error = r.stderr.decode(errors="replace")[-180:]
            errors.append(error)
            if len(errors) >= 2 and all("404" in e for e in errors):
                break
            time.sleep(attempt + 1)
        if downloaded_url is None:
            temporary.unlink(missing_ok=True)
            return {**group, "fetch_status": "unavailable", "failure_kind": "missing_source" if all("404" in e for e in errors) else "network_error",
                    "error": " | ".join(errors)[-500:]}
        os.replace(temporary, path)
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            size = im.size
        return {**group, "fetch_status": "downloaded", "sha256": sha(path), "dimensions": size}
    except Exception as e:
        return {**group, "fetch_status": "unavailable", "error": str(e)}


def sheets(items: list[dict], *, stage: bool = False) -> None:
    directory = WORK / ("cutout_sheets" if stage else "source_sheets")
    directory.mkdir(exist_ok=True)
    good = [g for g in items if g.get("prepared")] if stage else [g for g in items if g.get("fetch_status") == "downloaded"]
    for start in range(0, len(good), 24):
        part = good[start:start + 24]
        page = Image.new("RGB", (6 * 205, 4 * 245), "#e8e8e8")
        draw = ImageDraw.Draw(page)
        labels = []
        for i, g in enumerate(part):
            path = WORK / g["staged_file"] if stage else WORK / "sources" / (g["id"] + ".jpg")
            with Image.open(path) as source:
                im = pp.circle_preview(source.convert("RGBA"), "#b2182b" if i % 2 else "#2166ac", 185) if stage else source.convert("RGB")
                im.thumbnail((185, 210))
                x, y = i % 6 * 205, i // 6 * 245
                page.paste(im, (x + (205 - im.width) // 2, y))
            draw.text((x + 4, y + 212), g["id"] + " " + g["name"][:25], fill="black")
            labels.append({"cell": i, "id": g["id"], "name": g["name"]})
        page.save(directory / f"sheet_{start // 24:02}.png")
        write(directory / f"sheet_{start // 24:02}.json", labels)


def fetch() -> None:
    groups = read(WORK / "congress_matches.json", [])
    downloaded = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, result in enumerate(pool.map(fetch_one, groups), 1):
            downloaded.append(result)
            if i % 50 == 0:
                print(f"Downloaded/reviewed source {i}/{len(groups)}", flush=True)
    write(WORK / "sources.json", downloaded)
    sheets(downloaded)
    print(json.dumps(dict(Counter(g["fetch_status"] for g in downloaded))), flush=True)


def source_review_approved(group: dict, approval: dict | None) -> bool:
    """An outdoor setting needs explicit portrait and even-light review."""
    if not approval or not group.get("sha256") or approval.get("source_sha256") != group["sha256"]:
        return False
    if approval.get("capture_setting") == "posed_outdoor":
        return approval.get("portrait_suitable") is True and approval.get("lighting_consistent") is True
    return bool(approval.get("formal_indoor") is True or (
        approval.get("portrait_suitable") is True and approval.get("lighting_consistent") is True
        and approval.get("capture_setting") in {"posed_indoor", "indoor_portrait_crop", "posed_portrait"}))


def remove_detached_components(alpha):
    """Prune distant fragments in one image pass, preserving nearby hair/jewelry."""
    import numpy as np
    from scipy import ndimage

    components, count = ndimage.label(alpha > 4)
    if count > 1:
        areas = np.bincount(components.ravel())
        main_label = int(areas[1:].argmax()) + 1
        distance = ndimage.distance_transform_edt(components != main_label)
        # The old loop rescanned the entire image for every component. A
        # labelled reduction gives the same minimum distances in O(pixels).
        minima = ndimage.minimum(distance, labels=components, index=np.arange(1, count + 1))
        drop = np.zeros(count + 1, dtype=bool)
        drop[1:] = minima > max(alpha.shape) * .015
        alpha[drop[components]] = 0
    return alpha


def prepare() -> None:
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    os.environ.setdefault("NUMBA_NUM_THREADS", "2")
    lower_priority()
    from rembg import new_session
    import numpy as np

    approvals = read(WORK / "approvals.json", {})
    # The general U2-Net mask removes attached flags more reliably than the
    # human-segmentation mask on the reviewed official-portrait examples.
    sessions = {}
    results = []
    previous = {g["id"]: g for g in read(WORK / "prepared.json", [])}
    (WORK / "staged").mkdir(exist_ok=True)
    source_records = read(WORK / "sources.json", read(WORK / "partial_sources.json", [])) + read(WORK / "manual_sources.json", [])
    for g in source_records:
        approved = approvals.get(g["id"])
        if not source_review_approved(g, approved):
            continue
        source_path = WORK / "sources" / (g["id"] + ".jpg")
        assert sha(source_path) == approved["source_sha256"]
        prior = previous.get(g["id"], {})
        mask_model = approved.get("mask_model", "u2net")
        if mask_model not in {"u2net", "u2net_human_seg", "u2netp"}:
            raise ValueError("Only reviewed, non-generative segmentation models are supported")
        if (prior.get("sha256") == g["sha256"] and prior.get("mask_model") == mask_model
                and prior.get("approval", {}).get("background_polygons") == approved.get("background_polygons")
                and (WORK / prior.get("cutout_file", "missing")).is_file()):
            results.append({**prior, **g, "approval": approved})
            continue
        original = ImageOps.exif_transpose(Image.open(source_path)).convert("RGB")
        minimum = approved.get("minimum_source_long_edge", 400)
        if minimum not in {240, 300, 400}:
            raise ValueError("Small official originals require an explicit reviewed 240/300px exception")
        if max(original.size) < minimum:
            continue
        if mask_model not in sessions:
            sessions[mask_model] = new_session(mask_model, providers=["CPUExecutionProvider"])
        alpha = np.array(sessions[mask_model].predict(original)[0].convert("L"), copy=True)
        alpha[alpha < 4] = 0
        alpha[alpha > 250] = 255
        # Drop detached background specks, keeping nearby hair and jewellery.
        if original.width * original.height <= 2_000_000:
            remove_detached_components(alpha)
        mask = Image.fromarray(alpha)
        if approved.get("background_polygons"):
            draw = ImageDraw.Draw(mask)
            for polygon in approved["background_polygons"]:
                draw.polygon([(round(x * original.width), round(y * original.height)) for x, y in polygon], fill=0)
        cutout = original.convert("RGBA")
        cutout.putalpha(mask)
        assert ImageChops.difference(original, cutout.convert("RGB")).getbbox() is None
        cutfile = f"staged/{g['id']}_native.png"
        cutout.save(WORK / cutfile)
        box = pp.head_and_shoulders_box(cutout)
        if not box:
            continue
        framed = pp.frame(cutout, box)
        staged = f"staged/{g['id']}.png"
        save_framed(framed, WORK / staged, g)
        issues = studio_issues(framed)
        results.append({**g, "prepared": True, "staged_file": staged, "cutout_file": cutfile, "crop_box": box,
                        "staged_sha256": sha(WORK / staged), "issues": issues, "approval": approved, "mask_model": mask_model,
                        "quality": {"width": 512, "height": 256, **pp.alpha_profile(framed)}})
        if len(results) % 25 == 0:
            write(WORK / "prepared.json", results)
            print(f"Prepared {len(results)} photographic cutouts", flush=True)
    write(WORK / "prepared.json", results)
    sheets(results, stage=True)
    print(f"Prepared {len(results)}; source RGB preserved; waiting for cutout review", flush=True)


def studio_crop_box(face: tuple[int, int, int, int], image_size: tuple[int, int], subject_top: int, center_x: float | None = None) -> tuple[int, int, int, int]:
    """Keep hair and the entire face; never infer a crop from shoulder width."""
    x, y, width, height = face
    top = max(0, min(round(y - height * .30), round(subject_top - height * .04)))
    bottom = min(image_size[1], round(y + height * 1.55))
    # Source pictures that already end at the collar cannot be extended with
    # invented clothing. Keep the original bottom and all existing face pixels.
    bottom = max(bottom, y + height)
    crop_width = max(round(width * 2.2), round((bottom - top) * 1.12))
    center = x + width / 2 if center_x is None else center_x
    return round(center - crop_width / 2), top, round(center + crop_width / 2), bottom


def head_center_x(image: Image.Image, face: tuple[float, float, float, float]) -> float | None:
    """Locate the head silhouette at temple/ear height, independent of shoulders.

    Eye landmarks drift toward the visible side of a turned face. Centering
    those alone leaves the photographed head off-center. Use only foreground
    alpha within the face's neighborhood; distant objects are excluded.
    """
    import numpy as np
    from scipy import ndimage

    x, y, width, height = face
    if width <= 0 or height <= 0:
        return None
    left, right = max(0, int(x - width * .45)), min(image.width, int(x + width * 1.45))
    top, bottom = max(0, int(y + height * .12)), min(image.height, int(y + height * .60))
    if left >= right or top >= bottom:
        return None
    mask = np.asarray(image.getchannel("A").crop((left, top, right, bottom))) > 64
    labels, count = ndimage.label(mask)
    if not count:
        return None
    areas = np.bincount(labels.ravel())
    mask = labels == (int(areas[1:].argmax()) + 1)
    centers = []
    for row in mask:
        columns = np.flatnonzero(row)
        if len(columns) >= width * .45:
            centers.append(left + (float(columns[0]) + float(columns[-1])) / 2)
    if len(centers) < max(2, (bottom - top) * .5):
        return None
    center = float(np.median(centers))
    return center if abs(center - (x + width / 2)) <= width * .30 else None


def reframe() -> None:
    """Locate a face for cropping only; never identify or generate a person."""
    import cv2
    import numpy as np

    detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    # Position detection only: no identity features, face changes or generation.
    # YuNet avoids the flag/star false positives seen in some full-body photos.
    face_model = None
    model_path = WORK / "face_detection_yunet_2023mar.onnx"
    if model_path.exists():
        assert sha(model_path) == "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4", "Unverified crop-coordinate model"
        face_model = cv2.FaceDetectorYN.create(str(model_path), "", (600, 600), .85, .3, 5000)
    results = read(WORK / "prepared.json", [])
    missing = []
    for g in results:
        if g.get("framing") in {"face-position-only-v1", "face-position-only-v2-yunet", "face-position-only-v3-protected", "face-position-only-v4-centered", "head-silhouette-v5-centered"} and sha(WORK / g["staged_file"]) == g["staged_sha256"]:
            g["issues"] = studio_issues(Image.open(WORK / g["staged_file"]).convert("RGBA"))
            if g.get("face_landmarks"):
                g["issues"] += face_alpha_issues(Image.open(WORK / g["cutout_file"]).convert("RGBA"), g["face_landmarks"])
            continue
        original = ImageOps.exif_transpose(Image.open(WORK / "sources" / (g["id"] + ".jpg"))).convert("RGB")
        small = original.copy()
        small.thumbnail((900, 900))
        if face_model is not None:
            face_model.setInputSize(small.size)
            _, detections = face_model.detect(cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2BGR))
            faces = [] if detections is None else [tuple(float(v) for v in f[:4]) for f in detections]
            landmark_boxes = {} if detections is None else {tuple(float(v) for v in f[:4]): f[4:14].reshape(5, 2) for f in detections}
        else:
            gray = cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2GRAY)
            faces = detector.detectMultiScale(cv2.equalizeHist(gray), scaleFactor=1.07, minNeighbors=5,
                                              minSize=(max(24, round(small.width * .13)), max(24, round(small.height * .10))))
        faces = [f for f in faces if .15 < (f[0] + f[2] / 2) / small.width < .85 and f[1] < small.height * .65]
        manual_face = g["approval"].get("manual_face_box")
        if not faces and not manual_face:
            g["issues"] = ["Face crop needs manual review; no reliable face box"]
            missing.append(g["id"])
            continue
        if manual_face:
            face = tuple(manual_face)
            landmarks = []
        else:
            selected = max(faces, key=lambda f: f[2] * f[3])
            x, y, w, h = selected
            scale = original.width / small.width
            face = tuple(round(float(v) * scale) for v in (x, y, w, h))
            landmarks = [[round(float(x)*scale), round(float(y)*scale)] for x,y in landmark_boxes.get(tuple(selected), [])] if face_model is not None else []
        native = Image.open(WORK / g["cutout_file"]).convert("RGBA")
        if landmarks:
            native = protect_face_foreground(native, landmarks)
            native.save(WORK / g["cutout_file"])
        bounds = pp.subject_box(native)
        center_x = head_center_x(native, face)
        if center_x is None:
            center_x = (landmarks[0][0] + landmarks[1][0]) / 2 if landmarks else None
        box = studio_crop_box(face, original.size, bounds[1] if bounds else face[1], center_x=center_x)
        framed = pp.frame(native, box)
        save_framed(framed, WORK / g["staged_file"], g)
        g.update(crop_box=box, face_box=face, face_landmarks=landmarks, framing="head-silhouette-v5-centered", staged_sha256=sha(WORK / g["staged_file"]),
                 mask_model=g.get("mask_model", "u2net"), issues=studio_issues(framed)+face_alpha_issues(native, landmarks), quality={"width": 512, "height": 256, **pp.alpha_profile(framed)})
    write(WORK / "prepared.json", results)
    sheets(results, stage=True)
    print(json.dumps({"reframed": len(results) - len(missing), "manual_crop_review": missing}), flush=True)


def publish(only_ids: set[str] | None = None) -> None:
    from ingestion.portrait_tool import write_credits

    approvals = read(WORK / "cutout_approvals.json", {})
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as read_db:
        fec_ids = dict(read_db.execute("select candidate_id,fec_candidate_id from fec_candidate_mappings"))
    approved = []
    for g in read(WORK / "prepared.json", []):
        if only_ids is not None and g["id"] not in only_ids:
            continue
        if approvals.get(g["id"], {}).get("sha256") != g["staged_sha256"] or g["issues"]:
            continue
        assert source_review_approved(g, g.get("approval")), "Portrait source/lighting review is missing"
        source_path = WORK / "sources" / (g["id"] + ".jpg")
        from app.services.us_portrait_policy import LICENSES, owner_selected_source
        source_review = {"sha256": g["sha256"], "file_page": g["source_page"]}
        assert g["rights"]["license"] in LICENSES or owner_selected_source(source_review, g["rights"]), "Reuse evidence or explicit owner display decision is missing"
        assert sha(source_path) == g["approval"]["source_sha256"]
        native = Image.open(WORK / g["cutout_file"]).convert("RGBA")
        original = ImageOps.exif_transpose(Image.open(source_path)).convert("RGB")
        assert native.size == original.size and ImageChops.difference(native.convert("RGB"), original).getbbox() is None
        assert not face_alpha_issues(native, g.get("face_landmarks", []))
        framed = Image.open(WORK / g["staged_file"]).convert("RGBA")
        assert framed.tobytes() == pp.frame(native, tuple(g["crop_box"])).tobytes()
        if original.info.get("icc_profile"):
            assert framed.info.get("icc_profile") == original.info["icc_profile"], "Original photo color profile was lost"
        assert sha(WORK / g["staged_file"]) == g["staged_sha256"]
        assert pp.is_true_cutout(framed) and not studio_issues(framed)
        rows = publication_rows(g, fec_ids)
        if rows:
            approved.append((g, rows))
    registry = pm.load()
    before_hash = sha(pm.MANIFEST_PATH)
    journal = read(WORK / "publication.json", [])
    stamp = pm.now_iso().replace(":", "-")
    backup = WORK / "backups" / stamp
    backup.mkdir(parents=True)
    shutil.copy2(pm.MANIFEST_PATH, backup / "portrait_manifest.json")
    credit_path = STATIC / "data/portrait_credits.json"
    shutil.copy2(credit_path, backup / "portrait_credits.json")
    created = []
    published = []
    db = sqlite3.connect(DB, timeout=60)
    committed = False
    try:
        db.execute("BEGIN IMMEDIATE")
        assert sha(pm.MANIFEST_PATH) == before_hash, "Portrait manifest changed during review"
        for g, rows in approved:
            url = f"/static/images/portraits/us_studio/{g['id']}-{g['staged_sha256'][:12]}.png"
            targets = []
            for row in rows:
                actual = db.execute("select c.name,c.photo_url,s.abbr,o.type from candidates c join races r on r.id=c.race_id join offices o on o.id=r.office_id join states s on s.fips=o.state_fips where c.id=?", (row["id"],)).fetchone()
                assert actual and actual[0] == row["name"] and actual[2:] == (row["state"], row["office"])
                # Preserve a better portrait already verified under the same rule.
                old_asset = registry["assets"].get((actual[1] or "").split("?")[0], {})
                # A user-requested correction can supersede an earlier review,
                # but only for explicit candidate IDs and the reviewed old URL.
                replacing = row["id"] in g["approval"].get("replace_candidate_ids", [])
                reviewed_old = pm.is_verified_portrait(actual[1], registry)
                if reviewed_old and not replacing:
                    continue
                if reviewed_old and actual[1] != row["photo_url"]:
                    # The specific reviewed replacement was already applied or
                    # superseded. Do not reuse an old authorization indefinitely.
                    continue
                previous_person = registry["people"].get(old_asset.get("person"), {})
                previous_date = photo_recency(previous_person.get("source", {}).get("photo_date"))
                incoming_date = photo_recency(g.get("photo_date"))
                if replacing and previous_date and (not incoming_date or incoming_date < previous_date):
                    raise ValueError(f"Candidate {row['id']}: an older or undated photograph cannot replace the reviewed portrait dated {previous_date}")
                if actual[1] == url:
                    continue
                assert actual[1] == row["photo_url"], f"Candidate {row['id']} photo changed since discovery"
                targets.append({"id": row["id"], "name": actual[0], "state": actual[2], "office": actual[3], "old": actual[1], "new": url})
            if not targets:
                continue
            final = STATIC / url.removeprefix("/static/")
            final.parent.mkdir(parents=True, exist_ok=True)
            if final.exists():
                assert sha(final) == g["staged_sha256"]
            else:
                shutil.copyfile(WORK / g["staged_file"], final)
                created.append(final)
            qid = g["member"]["id"].get("wikidata")
            person_id = g.get("person_id") or qid or "US-Congress-" + g["id"]
            previous_people = {registry["assets"].get((t["old"] or "").split("?")[0], {}).get("person") for t in targets}
            previous_people.discard(None)
            if len(previous_people) == 1:
                previous_id = next(iter(previous_people))
                previous = registry["people"].get(previous_id, {})
                same_qid = bool(qid and previous.get("wikidata") == qid)
                reviewed_local_identity = (not previous.get("wikidata") and previous.get("country", "").upper() == "USA"
                                           and g["name"] in previous.get("names", []))
                if same_qid or reviewed_local_identity:
                    person_id = previous_id
            source = {"url": g["source_url"], "file_page": g["source_page"], "sha256": g["sha256"],
                      "width": g["dimensions"][0], "height": g["dimensions"][1], "identity_id": g["id"], "collection": g.get("source_collection", PERMISSIONS)}
            if g.get("photo_date"):
                source["photo_date"] = g["photo_date"]
            if g.get("official_page"):
                source["official_page"] = g["official_page"]
            if g.get("original_file"):
                source["original_file"] = g["original_file"]
            if g.get("rendition"):
                source["rendition"] = g["rendition"]
            if g.get("local_processing"):
                source["local_processing"] = g["local_processing"]
            if g.get("office_history_evidence"):
                source["office_history_evidence"] = g["office_history_evidence"]
            rights = {**g["rights"], "attribution_required": g["rights"].get("attribution_required", False),
                      "modification_notice": "Background alpha mask only; original photographic RGB preserved before crop and resize. No generative edits."}
            # Scoped aliases avoid assigning common U.S. names to other people
            # through the older name-only JSON lookup. DB assignment uses IDs.
            names = [f"{g['name']} (U.S., {state})" for state in sorted({r['state'] for r in rows})]
            pm.publish(registry, pid=person_id, names=names, qid=qid,
                       evidence=g.get("identity_evidence", f"Bioguide {g['id']}; name, party, state and congressional office/district matched against {DATASET}; reviewed source and candidate records."),
                       source=source, rights=rights, static_path=url, derivative=final,
                       recipe={"version": "studio-mask-v1; portrait-v1", "model": g.get("mask_model", "u2net"), "generative": False,
                               "source_rgb_unchanged": True, "crop_box": g["crop_box"], "framing": g.get("framing"), "face_box": g.get("face_box"), "face_landmarks": g.get("face_landmarks")},
                       quality=g["quality"])
            capture_setting = g["approval"].get("capture_setting", "formal_indoor")
            registry["assets"][url].update(studio_approved=bool(g["approval"].get("formal_indoor")),
                                           portrait_approved=True, photographic=True, capture_setting=capture_setting,
                                           owner_use_approved=owner_selected_source(source, rights))
            registry["people"][person_id].update(country="USA", capture_setting=capture_setting, candidate_ids=[t["id"] for t in targets])
            registry["people"][person_id]["government_id"] = g.get("government_person_id", g["id"])
            if g.get("source_kind", "congress") == "congress":
                registry["people"][person_id]["bioguide"] = g["id"]
            from app.services.us_portrait_policy import OFFICES, reviewed_paths
            if any(target["office"] in OFFICES for target in targets):
                assert url in reviewed_paths(registry), "Portrait lacks a complete source and display-approval record"
            for target in targets:
                db.execute("update candidates set photo_url=? where id=?", (url, target["id"]))
            published.append({"id": g["id"], "name": g["name"], "source": source, "rights": rights, "url": url,
                              "sha256": g["staged_sha256"], "candidates": targets, "backup": str(backup.relative_to(ROOT)), "at": pm.now_iso()})
        pm.save(registry)
        write_credits()
        write(backup / "candidate_changes.json", published)
        db.commit()
        committed = True
        write(WORK / "publication.json", journal + published)
    except BaseException:
        if not committed:
            db.rollback()
            shutil.copy2(backup / "portrait_manifest.json", pm.MANIFEST_PATH)
            shutil.copy2(backup / "portrait_credits.json", credit_path)
            for file in created:
                file.unlink(missing_ok=True)
        raise
    finally:
        db.close()
    print(json.dumps({"people_published": len(published), "candidate_records_updated": sum(len(r['candidates']) for r in published)}), flush=True)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["discover", "fetch", "prepare", "reframe", "publish"])
    parser.add_argument("--only", nargs="+", help="Publish only these reviewed source IDs (useful for specific corrections)")
    args = parser.parse_args()
    if args.only and args.command != "publish":
        parser.error("--only is supported for publish only")
    if args.command == "publish":
        publish(set(args.only) if args.only else None)
    else:
        globals()[args.command]()


if __name__ == "__main__":
    main()
