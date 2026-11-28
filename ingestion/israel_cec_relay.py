"""Receives what the Central Elections Committee's results pages send to a person's OWN browser, when this machine itself cannot reach the CEC (its servers time out or refuse connections from here).

Two ways in, both local and both only ever STORING what the person's browser already received -- nothing is fetched from the CEC by this program, and nothing is parsed or published here:
  * a short script pasted into the browser's developer console on the CEC results page (scripts/israel_cec_relay_snippet.js) forwards every JSON / CSV / text response the page loads to this server
    (POST /api/israel/relay, accepted from this computer only);
  * `python -m ingestion.israel_cec_relay har FILE.har` unpacks a HAR file saved from the browser's Network tab ("Save all as HAR with content") into the same folder.

Each captured response is saved under data/israel_cec_relay/ as one small JSON file {url, pageUrl, status, contentType, capturedAt, body}. Only responses whose URL is on a bechirot.gov.il or data.gov.il host
are kept, each is size-limited, and the folder keeps the newest MAX_FILES. The
collector can consume verified current-election CSV responses using the common
export parser. Other JSON/HTML responses remain diagnostic evidence only; an
unknown payload schema is never automatically interpreted as votes.

  python -m ingestion.israel_cec_relay summary        # what has been captured (URL, size, time), newest first
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
RELAY_DIR = ROOT / "data" / "israel_cec_relay"
ALLOWED_HOST_SUFFIXES = ("bechirot.gov.il", "data.gov.il")
MAX_BODY_BYTES = 8 * 1024 * 1024
MAX_FILES = 400
TEXT_TYPES = ("json", "csv", "text", "xml")


def valid_csv_digest(entry: dict) -> str | None:
    """Only real current-election CSVs can wake the results publisher."""
    from app.services.israel_cec_sources import election_url
    from ingestion import israel_cec_import as imp

    url = str(entry.get("url") or "")
    if entry.get("status") != 200 or not election_url(url, 26) or not urlparse(url).path.lower().endswith(".csv"):
        return None
    body = entry.get("body")
    if not isinstance(body, str) or len(body.encode("utf-8")) > MAX_BODY_BYTES:
        raise ValueError("missing or oversized CSV body")
    rows = imp.read_export_bytes(body.encode("utf-8"))
    localities = imp.parse_export_rows(rows)
    if not localities or not sum(loc.valid_votes for loc in localities):
        return None
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def host_allowed(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return (parsed.scheme == "https" and not parsed.username and not parsed.password
                and parsed.port in (None, 443)
                and any(host == s or host.endswith("." + s) for s in ALLOWED_HOST_SUFFIXES))
    except ValueError:
        return False


def store(entry: dict, directory: Path = RELAY_DIR, now: datetime | None = None) -> Path | None:
    """Saves one captured response; returns the file, or None when it is not stored (a foreign host, an empty or oversized body, or a type that is not text)."""
    url = str(entry.get("url") or "")
    body = entry.get("body")
    if not host_allowed(url) or not isinstance(body, str) or not body:
        return None
    if len(body.encode("utf-8", "ignore")) > MAX_BODY_BYTES:
        return None
    content_type = str(entry.get("contentType") or "").lower()
    if content_type and not any(t in content_type for t in TEXT_TYPES):
        return None
    directory.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%S%fZ")
    digest = hashlib.sha256((url + body).encode("utf-8", "ignore")).hexdigest()[:10]
    path = directory / f"{stamp}_{digest}.json"
    record = {"url": url, "pageUrl": str(entry.get("pageUrl") or "")[:500], "status": entry.get("status"), "contentType": content_type, "capturedAt": stamp, "body": body,
              "captureVerified": entry.get("captureVerified") is True, "sourceAsOf": entry.get("sourceAsOf")}
    atomic_write_json(path, record)
    prune(directory)
    return path


def prune(directory: Path = RELAY_DIR, keep: int = MAX_FILES) -> None:
    files = sorted(directory.glob("*.json"))
    for old in files[:-keep]:
        old.unlink(missing_ok=True)


def import_har(path: Path, directory: Path = RELAY_DIR) -> int:
    """Stores every text response in a HAR file (browser Network tab export); returns how many were kept."""
    if path.stat().st_size > 128 * 1024 * 1024:
        raise ValueError("HAR exceeds 128 MB; export only the relevant result requests")
    kept = 0
    for item in json.loads(path.read_text(encoding="utf-8")).get("log", {}).get("entries", []):
        content = (item.get("response") or {}).get("content") or {}
        text = content.get("text")
        if text and content.get("encoding") == "base64":
            try:
                raw = base64.b64decode(text, validate=True)
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw.decode("cp1255")
            except ValueError:
                continue
        if store({"url": (item.get("request") or {}).get("url"), "status": (item.get("response") or {}).get("status"), "contentType": content.get("mimeType"), "body": text, "captureVerified": True}, directory):
            kept += 1
    return kept


def summary(directory: Path = RELAY_DIR) -> list[dict]:
    rows = []
    for path in sorted(directory.glob("*.json"), reverse=True) if directory.exists() else []:
        record = json.loads(path.read_text(encoding="utf-8"))
        rows.append({"file": path.name, "url": record["url"], "bytes": len(record["body"]), "capturedAt": record["capturedAt"]})
    return rows


def main(argv: list[str]) -> int:
    if argv[:1] == ["har"] and len(argv) == 2:
        print(f"kept {import_har(Path(argv[1]))} responses in {RELAY_DIR}")
        return 0
    if argv[:1] == ["summary"]:
        for row in summary()[:60]:
            print(f"{row['capturedAt']}  {row['bytes']:>9,}  {row['url'][:150]}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
