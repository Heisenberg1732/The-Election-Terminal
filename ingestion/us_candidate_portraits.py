"""Fetch resumable source leads for real U.S. candidate offices.

Uses the all-office career inventory, including state legislatures. Downloading
is not approval: source identity, the actual photograph and its circular cutout
still pass through us_studio_portraits before publication. Never changes votes,
candidate identities, photo references, or the application's public interfaces.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
from io import BytesIO
from pathlib import Path
import re
import threading
import time
from urllib.parse import unquote, urlparse

from PIL import Image, UnidentifiedImageError
import requests

from app.services.us_portrait_policy import reviewed_paths
from ingestion import portrait_manifest as pm, us_office_portraits as office, us_studio_portraits as studio

WORK = office.WORK / "all_us"
EXCLUDED = {"BALLOT_MEASURE", "HYPOTHETICAL_MARGIN"}
_locks = defaultdict(threading.Lock)
_blocked = set()
_source_failures = defaultdict(int)
_local = threading.local()


def compatible_identity(row: dict, lead: dict) -> bool:
    """Reject conflicting states, middle names, suffixes and party families."""
    name = lead.get("record_name", "")
    if row.get("state") != lead.get("state") or row.get("office") in EXCLUDED:
        return False
    if not studio.label_matches(name, [row.get("name", "")]):
        return False
    left, right = studio.tokens(name), studio.tokens(row["name"])
    if len(left) > 2 and len(right) > 2:
        if not (left[1].startswith(right[1]) or right[1].startswith(left[1])):
            return False
    suffix = lambda value: re.search(r"\b(jr|sr|ii|iii|iv)\.?\s*$", value, re.I)
    a, b = suffix(name), suffix(row["name"])
    if a and b and a[1].lower() != b[1].lower():
        return False
    family = studio.party_family(row.get("party"))
    known = {studio.party_family(p) for p in lead.get("party_history", [])} - {"OTHER"}
    return not (family in {"DEM", "REP"} and known and family not in known)


def district_key(value: str | None) -> str:
    value = studio.fold(value or "")
    value = re.sub(r"\b(\d+)(st|nd|rd|th)\b", r"\1", value)
    value = re.sub(r"\b(state|house|senate|senatorial|assembly|representative|district|number|no|and)\b", "", value)
    value = re.sub(r"[^a-z0-9]", "", value)
    return value.lstrip("0") or ("0" if value else "")


def role_matches_candidate(row: dict, lead: dict, district_names: dict | None = None) -> bool:
    """A same-name state legislator is not automatically a federal candidate.

    Native district names may come from the program's existing sourced map
    boundaries, e.g. Massachusetts's '7th Hampden' and its Census ID '050'.
    """
    chamber = {"STATE_LEG_UPPER": "upper", "STATE_LEG_LOWER": "lower", "STATE_HOUSE": "lower"}.get(row["office"])
    if chamber:
        alternatives = {district_key(row.get("district"))}
        native = (district_names or {}).get((row["state"], row["office"], row.get("district")))
        if native:
            alternatives.add(district_key(native))
        alternatives.discard("")
        def matches(role):
            value = district_key(str(role.get("district", "")))
            # Idaho's two House positions share one sourced map district.
            if row["state"] == "ID" and chamber == "lower" and re.fullmatch(r"\d+[ab]", value):
                position = row.get("seat_position")
                if position and str(position).lower() != value[-1]:
                    return False
                value = value[:-1]
            return role.get("type") == chamber and value in alternatives
        return any(matches(r) for r in lead.get("role_history", []))
    role = {"GOVERNOR": "governor", "ATTORNEY_GENERAL": "attorneygeneral",
            "SECRETARY_OF_STATE": "secretaryofstate", "LIEUTENANT_GOVERNOR": "lieutenantgovernor"}.get(row["office"])
    def executive_type(value):
        value = re.sub(r"[^a-z]", "", studio.fold(value))
        return "lieutenantgovernor" if value == "ltgovernor" else value
    return bool(role and any(executive_type(r.get("type", "")) == role for r in lead.get("role_history", [])))


def source_hold(lead: dict) -> str | None:
    parsed = urlparse(lead.get("portrait_url_lead") or "")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return "No public photographic source URL"
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        return "Not a public source"
    if "ballotpedia" in parsed.path.lower() or any(p in host for p in ["gettyimages", "nbcnews", "nbcuni"]):
        return "Find the original government/candidate/employer release"
    if host.endswith("legis.iowa.gov") or host.endswith("legislature.maine.gov") or host.endswith("mainelegislature.org"):
        return "Known source reuse restrictions; research a separate release"
    if re.search(r"(?:logo|placeholder|no[_-]?photo|default[_-]?image|seal)\b", parsed.path, re.I):
        return "Source URL identifies a logo or unavailable-photo asset"
    if lead.get("collection") == "retired" and re.search(r"(?:dist(?:rict)?)[/_-]?\d+", parsed.path, re.I):
        return "A retired officeholder's district URL may now show the successor; find a named release"
    return None


def primary_source_page(lead: dict) -> str:
    """Credit an actual publisher page, rather than a biography aggregator."""
    image = lead.get("final_url") or lead.get("source_url") or lead["portrait_url_lead"]
    image_host = (urlparse(image).hostname or "").removeprefix("www.")
    excluded = {"ballotpedia.org", "wikipedia.org", "votesmart.org", "linkedin.com"}
    choices = []
    for url in lead.get("official_source_leads", []):
        parsed = urlparse(url)
        host = (parsed.hostname or "").removeprefix("www.")
        if parsed.scheme not in {"http", "https"} or not host or any(host == x or host.endswith("." + x) for x in excluded):
            continue
        choices.append((host == image_host, len(parsed.path), url))
    return max(choices)[2] if choices else image


def cached_source(lead: dict, directory: Path, cached: dict | None) -> dict | None:
    """Reuse validated bytes, but always use the current candidate/role bindings."""
    url = lead.get("portrait_url_lead")
    if not cached or cached.get("status") != "downloaded" or cached.get("source_url") != url:
        return None
    source_id = "US-" + lead["state"] + "-" + hashlib.sha256((lead["government_person_id"] + url).encode()).hexdigest()[:16]
    file = directory / (source_id + ".img")
    if cached.get("id") != source_id or not file.is_file() or studio.sha(file) != cached.get("sha256"):
        return None
    # The earlier completed download decoded and validated this exact hash.
    # Avoid decoding thousands of large photographs again on every resume.
    return {**cached, **lead, "id": source_id, "source_url": url,
            "status": "downloaded", "file": str(file)}


def fetch_one(lead: dict, directory: Path, cached: dict | None = None) -> dict:
    url = lead["portrait_url_lead"]
    source_id = "US-" + lead["state"] + "-" + hashlib.sha256((lead["government_person_id"] + url).encode()).hexdigest()[:16]
    record = {**lead, "id": source_id, "source_url": url}
    file = directory / (source_id + ".img")
    hold = source_hold(lead)
    if hold:
        return {**record, "status": "held", "reason": hold}
    reused = cached_source(lead, directory, cached)
    if reused is not None:
        return reused
    if file.is_file():
        try:
            with Image.open(file) as image:
                if image.width * image.height > 36_000_000:
                    raise ValueError("Portrait source exceeds the pixel limit")
                image.load()
                record.update(status="downloaded", file=str(file), dimensions=list(image.size), sha256=studio.sha(file))
            return record
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    host = urlparse(url).hostname.lower()
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
        _local.session.headers["User-Agent"] = "ElectionTerminalPortraitResearch/1.0 (public election portrait research)"
    request_url = "https://" + url[7:] if url.startswith("http://") else url
    record["requested_url"] = request_url
    try:
        with _locks[host]:
            if host in _blocked:
                return {**record, "status": "deferred_host_limit", "reason": "Source repeatedly unavailable, denied access or requested a cooldown"}
            with _local.session.get(request_url, stream=True, timeout=(6, 16)) as response:
                record.update(http_status=response.status_code, final_url=response.url)
                if response.status_code in {403, 429}:
                    _source_failures[host] += 1
                    if response.status_code == 429 or _source_failures[host] >= 3:
                        _blocked.add(host)
                    return {**record, "status": "deferred", "retry_after": response.headers.get("Retry-After")}
                response.raise_for_status()
                raw = bytearray()
                for chunk in response.iter_content(65536):
                    raw.extend(chunk)
                    if len(raw) > 12_000_000:
                        raise ValueError("Portrait source exceeds the download limit")
            # Serialize requests to each source and avoid a tight download loop.
            time.sleep(.12)
        with Image.open(BytesIO(raw)) as image:
            if image.width * image.height > 36_000_000:
                raise ValueError("Portrait source exceeds the pixel limit")
            image.load()
            dimensions = list(image.size)
            exif = image.getexif()
            capture = exif.get_ifd(34665).get(36867) if exif else None
            # Reporting dimensions does not require another full-size RGB copy.
            # The actual source bytes stay intact; preparation applies EXIF.
            oriented_dimensions = dimensions[::-1] if exif.get(274) in {5, 6, 7, 8} else dimensions
            record.update(dimensions=dimensions, oriented_dimensions=oriented_dimensions, captured_exif=str(capture) if capture else None)
        file.write_bytes(raw)
        return {**record, "status": "downloaded", "file": str(file), "sha256": hashlib.sha256(raw).hexdigest()}
    except (requests.RequestException, OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        if isinstance(exc, requests.RequestException):
            with _locks[host]:
                _source_failures[host] += 1
                if _source_failures[host] >= 3:
                    _blocked.add(host)
        return {**record, "status": "source_error", "error": type(exc).__name__}


def fetch_sources(*, states=None, limit: int | None = None, workers: int = 4, include_reviewed: bool = False) -> dict:
    studio.lower_priority()
    WORK.mkdir(parents=True, exist_ok=True)
    directory = WORK / "portrait_sources"
    directory.mkdir(exist_ok=True)
    manifest = pm.load()
    allowed = reviewed_paths(manifest)
    rows = {r["id"]: r for r in studio.candidate_rows() if r["office"] not in EXCLUDED}
    records = studio.read(WORK / "state_office_career_leads.json", [])
    candidates = []
    for lead in records:
        if states and lead["state"] not in states:
            continue
        matches = [rows[r["id"]] for r in lead.get("rows", [])
                   if r["id"] in rows and (include_reviewed or rows[r["id"]]["photo_url"] not in allowed)
                   and compatible_identity(rows[r["id"]], lead)]
        if matches and lead.get("portrait_url_lead"):
            candidates.append({**lead, "rows": matches})
    # A source URL shared by different officeholders needs an individual page
    # check, particularly old district-number image links.
    url_people = defaultdict(set)
    for lead in candidates:
        url_people[lead["portrait_url_lead"]].add(lead["government_person_id"])
    for lead in candidates:
        lead["shared_position_url"] = len(url_people[lead["portrait_url_lead"]]) > 1
    candidates.sort(key=lambda g: (g["collection"] == "retired", g["state"], g["record_name"]))
    if limit is not None:
        candidates = candidates[:limit]
    # Interleave independent hosts. Four workers must not all sit waiting on
    # one state website while other states could be downloading politely.
    from collections import deque
    hosts = defaultdict(deque)
    for lead in candidates:
        hosts[urlparse(lead["portrait_url_lead"]).hostname].append(lead)
    ordered = []
    while hosts:
        for host in list(hosts):
            ordered.append(hosts[host].popleft())
            if not hosts[host]:
                del hosts[host]
    candidates = ordered
    ledger = {r["id"]: r for r in studio.read(WORK / "portrait_downloads.json", [])}
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 4))) as pool:
        def previous(lead):
            source_id = "US-" + lead["state"] + "-" + hashlib.sha256((lead["government_person_id"] + lead["portrait_url_lead"]).encode()).hexdigest()[:16]
            return ledger.get(source_id)
        futures = [pool.submit(fetch_one, lead, directory, previous(lead)) for lead in candidates]
        for future in as_completed(futures):
            record = future.result()
            ledger[record["id"]] = record
            done += 1
            if done % 40 == 0 or done == len(candidates):
                studio.write(WORK / "portrait_downloads.json", list(ledger.values()))
                print(f"Source checks: {done}/{len(candidates)}; downloaded {sum(r['status']=='downloaded' for r in ledger.values())}", flush=True)
    from collections import Counter
    summary = {"at": datetime.now(timezone.utc).isoformat(), "source_leads_checked": len(candidates),
               "included_already_reviewed_candidates": include_reviewed,
               "source_dispositions": dict(Counter(r["status"] for r in ledger.values())),
               "photos_published": 0, "note": "Downloading is not source/identity/crop approval. Original releases and actual photographs still need review."}
    studio.write(WORK / "portrait_download_summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["fetch"])
    parser.add_argument("--states", nargs="+")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--include-reviewed", action="store_true", help="Research potential newer sources too; does not authorize replacing an approved portrait")
    args = parser.parse_args()
    print(fetch_sources(states=set(args.states) if args.states else None, limit=args.limit, workers=args.workers, include_reviewed=args.include_reviewed))
