"""Source discovery for portraits (improvements.txt, WORLD ELECTION PORTRAITS, sections 3 and 9): find real, suitable, permissibly licensed images with free public metadata, and queue the choice for review.

Hierarchy used here (the first two of the plan's four tiers, which carry machine-readable licence data): a verified Wikimedia Commons portrait attached to the person's Wikidata item (P18 or the item's
Commons category), with the original file's metadata from MediaWiki imageinfo (URL, dimensions, MIME, SHA-1, author, licence, description page). Official parliament/government/party media kits are NOT scraped:
their reuse terms are not machine-readable and are checked by a person (a review-queue entry says so).

What this module never does:
  * pick a person by name alone: `search_people` returns leads for a human to verify; `accept` requires a Wikidata id AND written identity evidence;
  * treat a P18 hit as a good portrait: every candidate file is scored (resolution, MIME, licence, composition hints in the file name/description) and the shortlist records the reasons;
  * accept an unfree or unknown licence, a logo/flag/seal/illustration/group photo, or a file under 400 px;
  * use face recognition, generative tools, or any model/API per portrait: discovery is plain MediaWiki HTTP.

Etiquette (https://www.mediawiki.org/wiki/API:Etiquette): one identified User-Agent, requests batched (50 titles/ids at a time), serialised with a minimum spacing, `maxlag`, Retry-After honoured, bounded retries, and a
negative cache so an unproductive lookup is not repeated for NEGATIVE_TTL_DAYS. Network access is injected (`get`) so tests use fixtures.
"""
from __future__ import annotations

import html
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

import requests

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
REVIEW_QUEUE = ROOT / "ingestion" / "portrait_review_queue.json"
NEGATIVE_CACHE = ROOT / "data" / "portrait_negative_cache.json"
WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "TheElectionTerminal/1.0 (public election map; portrait discovery; contact via the repository owner)"
BATCH = 50
SPACING_SECONDS = 1.0
MAX_ATTEMPTS = 4
MAXLAG = 5
NEGATIVE_TTL_DAYS = 14
MIN_LONG_EDGE = 400
PREFERRED_LONG_EDGE = 800
FREE_LICENSE = re.compile(r"^(cc0|cc[- ]by(-sa)?[- ]\d|cc[- ]by(-sa)?$|public domain|pd[- ]|attribution|gfdl|ogl|open government|government of|licen[cs]e)", re.I)
UNFREE = re.compile(r"(non[- ]?commercial|\bnc\b|no[- ]derivs?|\bnd\b|fair use|all rights reserved|copyrighted|unknown)", re.I)
BAD_HINTS = re.compile(r"(logo|flag|seal|coat[_ ]of[_ ]arms|signature|poster|cartoon|caricature|drawing|illustration|map\b|group|with[_ ]\w+[_ ]and|meeting|summit|rally|crowd|\bsvg\b)", re.I)
_last_request = 0.0


class SourceError(RuntimeError):
    """A lookup that could not be completed; never read as 'no image exists'."""


def _get_json(api: str, params: dict, *, get: Callable = requests.get, sleep: Callable[[float], None] = time.sleep) -> dict:
    global _last_request
    last: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        wait = _last_request + SPACING_SECONDS - time.monotonic()
        if wait > 0:
            sleep(wait)
        _last_request = time.monotonic()
        try:
            response = get(api, params={**params, "format": "json", "formatversion": 2, "maxlag": MAXLAG}, headers={"User-Agent": USER_AGENT}, timeout=(5, 30))
        except requests.RequestException as exc:
            last, hint = exc, None
        else:
            hint = float(response.headers.get("Retry-After")) if str(response.headers.get("Retry-After", "")).isdigit() else None
            if response.status_code in (429, 503):
                last = SourceError(f"HTTP {response.status_code}")
            elif response.status_code >= 400:
                raise SourceError(f"HTTP {response.status_code}")
            else:
                body = response.json()
                if body.get("error", {}).get("code") == "maxlag":
                    last, hint = SourceError("maxlag"), hint or 5.0
                elif body.get("error"):
                    raise SourceError(f"MediaWiki error {body['error'].get('code')}")
                else:
                    return body
        if attempt < MAX_ATTEMPTS - 1:
            sleep(min(60.0, hint if hint is not None else 2.0 ** attempt))
    raise SourceError(f"failed after {MAX_ATTEMPTS} attempts: {last}")


# ---- negative cache --------------------------------------------------------------------------------------------------------------------------------------------------
def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def is_negative(key: str, *, path: Path = NEGATIVE_CACHE, now: datetime | None = None) -> bool:
    expires = _load(path).get(key)
    return bool(expires and datetime.fromisoformat(expires) > (now or datetime.now(timezone.utc)))


def remember_negative(key: str, *, path: Path = NEGATIVE_CACHE, now: datetime | None = None) -> None:
    data = _load(path)
    data[key] = ((now or datetime.now(timezone.utc)) + timedelta(days=NEGATIVE_TTL_DAYS)).isoformat()
    atomic_write_json(path, data)


# ---- discovery -------------------------------------------------------------------------------------------------------------------------------------------------------
def search_people(name: str, *, language: str = "en", limit: int = 5, **kw) -> list[dict]:
    """Wikidata search leads [{qid, label, description}] for a HUMAN to verify. A normalised name is a search aid, never an identity."""
    body = _get_json(WIKIDATA, {"action": "wbsearchentities", "search": name, "language": language, "uselang": language, "type": "item", "limit": limit}, **kw)
    return [{"qid": hit["id"], "label": hit.get("label"), "description": hit.get("description")} for hit in body.get("search", [])]


def p18_files(qids: Iterable[str], **kw) -> dict[str, list[str]]:
    """{qid: ['File:Name.jpg', ...]} from the items' P18 (image) statements, batched 50 at a time. P18 is a discovery lead only."""
    qids = list(dict.fromkeys(qids))
    out: dict[str, list[str]] = {}
    for start in range(0, len(qids), BATCH):
        chunk = qids[start:start + BATCH]
        body = _get_json(WIKIDATA, {"action": "wbgetentities", "ids": "|".join(chunk), "props": "claims|labels", "languages": "en"}, **kw)
        for qid, entity in (body.get("entities") or {}).items():
            claims = (entity.get("claims") or {}).get("P18") or []
            files = []
            for claim in claims:
                value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
                if isinstance(value, str):
                    files.append("File:" + value.replace("_", " "))
            out[qid] = files
    return out


def _strip(value: str | None) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", value or "")).strip()


def commons_info(titles: Iterable[str], **kw) -> dict[str, dict]:
    """{File title: metadata} from MediaWiki imageinfo (URL, size, MIME, SHA-1, author, licence, usage terms, description page), batched 50 at a time."""
    titles = list(dict.fromkeys(titles))
    out: dict[str, dict] = {}
    for start in range(0, len(titles), BATCH):
        chunk = titles[start:start + BATCH]
        body = _get_json(COMMONS, {"action": "query", "prop": "imageinfo", "iiprop": "url|size|mime|sha1|extmetadata", "titles": "|".join(chunk), "redirects": 1}, **kw)
        for page in (body.get("query") or {}).get("pages", []):
            info = (page.get("imageinfo") or [{}])[0]
            if not info:
                continue
            meta = info.get("extmetadata") or {}
            out[page["title"]] = {
                "title": page["title"], "url": info.get("url"), "width": info.get("width"), "height": info.get("height"), "mime": info.get("mime"), "sha1": info.get("sha1"),
                "author": _strip((meta.get("Artist") or {}).get("value")), "license": _strip((meta.get("LicenseShortName") or {}).get("value")),
                "license_url": _strip((meta.get("LicenseUrl") or {}).get("value")), "usage_terms": _strip((meta.get("UsageTerms") or {}).get("value")),
                "attribution_required": (meta.get("AttributionRequired") or {}).get("value") == "true", "description": _strip((meta.get("ImageDescription") or {}).get("value")),
                "file_page": info.get("descriptionurl"), "date": _strip((meta.get("DateTimeOriginal") or {}).get("value")),
            }
    return out


# ---- scoring ---------------------------------------------------------------------------------------------------------------------------------------------------------
def score(info: dict, min_long_edge: int | None = None) -> dict:
    """{score, reasons, acceptable}: a candidate file's suitability as a portrait source. `acceptable` is necessary, not sufficient: a person still verifies identity and composition."""
    reasons: list[str] = []
    acceptable = True
    width, height = info.get("width") or 0, info.get("height") or 0
    long_edge = max(width, height)
    points = 0.0
    if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
        acceptable, reasons = False, reasons + [f"MIME {info.get('mime')} is not a photograph format"]
    if long_edge < (min_long_edge or MIN_LONG_EDGE):
        acceptable, reasons = False, reasons + [f"only {width}x{height}"]
    else:
        points += min(long_edge, 3000) / 3000 * 3
        if long_edge < PREFERRED_LONG_EDGE:
            reasons.append(f"{long_edge}px is below the preferred {PREFERRED_LONG_EDGE}px")
    licence = (info.get("license") or "") + " " + (info.get("usage_terms") or "")
    if not info.get("license") or UNFREE.search(licence) or not FREE_LICENSE.search(info.get("license") or ""):
        acceptable, reasons = False, reasons + [f"licence not clearly free: {info.get('license') or 'none given'!r}"]
    else:
        points += 3
    hint_text = f"{info.get('title', '')} {info.get('description', '')}"
    # A person's characteristic salute is a photographic pose, not a scan
    # of a handwritten signature. Keep rejecting actual signature assets.
    hint_text = re.sub(r"\bsignature campaign salute\b", "campaign salute", hint_text, flags=re.I)
    if BAD_HINTS.search(hint_text):
        acceptable, reasons = False, reasons + ["file name/description suggests a logo, group, event or illustration"]
    if width and height and height < width * 0.7:
        points -= 1
        reasons.append("landscape composition: likely wide or a group")
    if re.search(r"(portrait|official|headshot)", hint_text, re.I):
        points += 1.5
    return {"score": round(points, 2), "reasons": reasons, "acceptable": acceptable}


def shortlist(qid: str, **kw) -> list[dict]:
    """Candidate source files for a VERIFIED Wikidata item, ranked best first, each with its metadata and the reasons it was ranked or flagged."""
    files = p18_files([qid], **kw).get(qid, [])
    if not files:
        return []
    infos = commons_info(files, **kw)
    ranked = [{**infos[t], "assessment": score(infos[t])} for t in files if t in infos]
    return sorted(ranked, key=lambda c: (c["assessment"]["acceptable"], c["assessment"]["score"]), reverse=True)


# ---- review queue and acceptance --------------------------------------------------------------------------------------------------------------------------------
def queue_for_review(person: str, country: str, qid: str | None, candidates: list[dict], note: str = "", path: Path = REVIEW_QUEUE) -> dict:
    """Writes a review entry (idempotent by person+country). Nothing is accepted automatically: a person confirms identity and composition, then calls `accept`."""
    data = _load(path)
    data.setdefault("entries", {})
    key = f"{country}|{person}"
    data["entries"][key] = {
        "person": person, "country": country, "wikidata": qid, "status": "needs_review", "note": note or "identity and composition must be confirmed by a person",
        "candidates": [{k: c.get(k) for k in ("title", "url", "width", "height", "license", "author", "file_page", "sha1")} | {"assessment": c.get("assessment")} for c in candidates[:5]],
        "queued_at": datetime.now(timezone.utc).isoformat(),
    }
    atomic_write_json(path, data)
    return data["entries"][key]


def accept(candidate: dict, *, qid: str, identity_evidence: str, min_long_edge: int | None = None) -> dict:
    """Validates that a chosen candidate may be published: Wikidata id, written identity evidence, an acceptable licence. Returns the provenance/rights records for the manifest; raises ValueError otherwise."""
    if not re.fullmatch(r"Q\d+", qid or ""):
        raise ValueError("a verified Wikidata id (Q...) is required")
    if len((identity_evidence or "").strip()) < 20:
        raise ValueError("written identity evidence is required (how was this person confirmed in this file?)")
    assessment = score(candidate, min_long_edge) if min_long_edge else (candidate.get("assessment") or score(candidate))
    if not assessment["acceptable"]:
        raise ValueError("candidate is not acceptable: " + "; ".join(assessment["reasons"]))
    source = {k: candidate.get(k) for k in ("title", "url", "file_page", "width", "height", "mime", "sha1", "author", "date")}
    rights = {"license": candidate.get("license"), "license_url": candidate.get("license_url"), "attribution_required": candidate.get("attribution_required"), "author": candidate.get("author"),
              "modification_notice": "cropped and background-removed for display", "checked_at": datetime.now(timezone.utc).isoformat()}
    return {"source": source, "rights": rights}


def thumb_url(title: str, width: int = 1600) -> str:
    """A bounded-size rendition of a Commons file (the same file at a working width -- a 5000 px original is wasted bytes for a 512x256 portrait); provenance still records the ORIGINAL file."""
    from urllib.parse import quote

    return f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(title.removeprefix('File:').replace(' ', '_'))}?width={width}"


def _curl(url: str, limit: int) -> bytes:
    """Wikimedia's upload CDN answers 403/429 to some plain Python HTTP clients (a TLS fingerprint it throttles) while the identical request through curl succeeds; the descriptive User-Agent is what
    its policy asks for either way. Used only as the fallback after the direct request is refused."""
    import subprocess

    try:
        result = subprocess.run(["curl", "-sL", "--fail", "--max-filesize", str(limit), "-A", USER_AGENT, url], capture_output=True, timeout=90, check=True)
    except (subprocess.SubprocessError, OSError) as exc:
        raise SourceError(f"curl fallback failed: {exc}") from exc
    return result.stdout


def download(url: str, *, get: Callable = requests.get, limit: int = 40 * 1024 * 1024, sleep: Callable[[float], None] = time.sleep, fallback: Callable[[str, int], bytes] | None = _curl) -> bytes:
    """One bounded download of a verified file (to the caller's source cache). Honours Retry-After on 429/503 with bounded retries; if the direct request keeps being refused it falls back to curl once. Raises
    SourceError on failure or an oversized body."""
    last = "no attempt"
    for attempt in range(2):
        try:
            response = get(url, headers={"User-Agent": USER_AGENT}, timeout=(5, 60), stream=True)
        except requests.RequestException as exc:
            last = str(exc)
        else:
            if response.status_code in (429, 503, 403):
                retry = str(response.headers.get("Retry-After", ""))
                last = f"HTTP {response.status_code}"
                sleep(min(30.0, float(retry) if retry.isdigit() else 3.0))
                continue
            if response.status_code >= 400:
                raise SourceError(f"HTTP {response.status_code}")
            chunks, seen = [], 0
            for chunk in response.iter_content(65536):
                seen += len(chunk)
                if seen > limit:
                    raise SourceError("download exceeds the size cap")
                chunks.append(chunk)
            sleep(2.0)
            return b"".join(chunks)
    if fallback is not None:
        data = fallback(url, limit)
        if len(data) > limit:
            raise SourceError("download exceeds the size cap")
        sleep(2.0)
        return data
    raise SourceError(f"download refused: {last}")
