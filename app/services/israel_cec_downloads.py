"""Pick up official CEC browser downloads without guessing their election.

Only expc/expb CSV names (including browser repeat suffixes) are considered.
The exact download must also have current-election provenance in Windows download
metadata or a sidecar. A filename alone cannot distinguish 2022 from 2026.
After strict validation, a hash-identified snapshot and atomic manifest are
written for the Israel updater. Download time is recorded as retrieval time;
source as-of time stays unknown unless supplied. No unrelated downloads are read.
See scripts/ISRAEL_CEC_ACCESS.md for explicit CSV/XLSX registration and diagnostics.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from app.services import israel_cec_client as cec
from ingestion import israel_cec_import as imp
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

POLL_SECONDS = 20
KEEP_FILES = 6
NAME_RE = re.compile(r"^(expc|expb)(?: \(\d+\))?\.csv$", re.I)


def provenance(path: Path) -> dict | None:
    """Filename alone cannot prove that expc.csv belongs to the 2026 election.

    Accept an explicit sidecar or Chrome/Edge's Windows download-origin metadata.
    Retrieval time is never relabelled as the source's publication time.
    """
    from app.services.israel_cec_sources import election_url

    sidecar = path.with_name(path.name + ".json")
    if sidecar.exists():
        value = json.loads(sidecar.read_text(encoding="utf-8"))
        if value.get("election") == 26 and election_url(value.get("sourceUrl", ""), 26):
            imp.parse_timestamp(value.get("asOf"))
            return value
        return None
    try:
        zone = Path(str(path) + ":Zone.Identifier").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    for line in zone.splitlines():
        # Windows may NUL-terminate this ADS field. The terminator is not part
        # of the public URL and must not be stored or sent as a query character.
        source = line[8:].strip().rstrip("\x00") if line.startswith("HostUrl=") else ""
        if source and election_url(source, 26):
            return {"election": 26, "sourceUrl": source, "asOf": None}
    return None


def downloads_dir() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home()) / "Downloads"


def candidates(directory: Path) -> list[Path]:
    """The CEC export files in the folder, newest first. Only the two exact export names count."""
    if not directory.exists():
        return []
    return sorted((p for p in directory.iterdir() if p.is_file() and NAME_RE.match(p.name)), key=lambda p: p.stat().st_mtime, reverse=True)


def validate(path: Path, wikitext: str = "") -> dict | None:
    """The file's facts (grain, valid votes, localities) when it is a real count, else None. A header-only file, a saved web page or rows that do not add up are not."""
    try:
        return _validate_bytes(path.read_bytes(), path.name)
    except (cec.CecSchemaError, ValueError, OSError):
        return None


def _validate_bytes(raw: bytes, name: str) -> dict | None:
    rows = imp.read_export_bytes(raw, name)
    localities = imp.parse_export_rows(rows)
    valid = sum(loc.valid_votes for loc in localities)
    if not localities or valid <= 0:
        return None
    grain = "station" if imp.STATION_COLUMN in rows[0] else "locality"
    return {"localities": len(localities), "validVotes": valid, "grain": grain}


def sync_once(downloads: Path | None = None, manual_dir: Path | None = None, now: datetime | None = None) -> str | None:
    """Takes the newest valid export if it is newer than the last one taken; returns the file name stored (None when nothing new)."""
    downloads = downloads or downloads_dir()
    manual_dir = manual_dir or imp.MANUAL_DIR
    for path in candidates(downloads):
        meta = provenance(path)
        if meta is None:
            continue  # leave an unverified/historical download untouched
        try:
            if path.stat().st_size > imp.MAX_BYTES:
                continue
            raw = path.read_bytes()
            facts = _validate_bytes(raw, path.name)
        except (cec.CecSchemaError, ValueError, OSError):
            continue
        if facts is None:
            continue
        digest = hashlib.sha256(raw).hexdigest()
        manifest_path = manual_dir / "manifest.json"
        manifest = imp._manifest(manual_dir) or {"files": {}}
        if any(meta.get("sha256") == digest for meta in manifest["files"].values()):
            return None                                                   # this exact file is already imported (the newest valid one): nothing new
        taken = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if manifest["files"] and max((imp.parse_timestamp(m.get("retrievedAt")) or datetime.min.replace(tzinfo=timezone.utc)) for m in manifest["files"].values()) >= taken:
            return None                                                   # an older download than what is already imported
        manual_dir.mkdir(parents=True, exist_ok=True)
        stored = f"{path.name[:4].lower()}_{taken.strftime('%Y%m%dT%H%M%SZ')}_{digest[:10]}.csv"
        temp = manual_dir / (stored + ".tmp")
        temp.write_bytes(raw)
        temp.replace(manual_dir / stored)
        manifest["files"][stored] = {"election": 26, "electionVerified": True, "asOf": meta.get("asOf"), "retrievedAt": taken.isoformat(), "sourceUrl": meta["sourceUrl"],
                                     "sha256": digest, "grain": facts["grain"], "validVotes": facts["validVotes"], "localities": facts["localities"]}
        for old in sorted(manifest["files"], key=lambda n: manifest["files"][n].get("retrievedAt") or "")[:-KEEP_FILES]:
            manifest["files"].pop(old, None)
            (manual_dir / old).unlink(missing_ok=True)
        atomic_write_json(manifest_path, manifest)
        logger.info("Israel CEC export taken: %s (%s, %d localities, %d valid votes)", stored, facts["grain"], facts["localities"], facts["validVotes"])
        return stored
    return None


async def run_forever() -> None:
    while True:
        try:
            stored = await asyncio.to_thread(sync_once)
            if stored:
                from app.services.israel_updater import request_refresh

                request_refresh(stored)
        except Exception:
            logger.exception("Israel CEC downloads pickup failed")
        await asyncio.sleep(POLL_SECONDS)
