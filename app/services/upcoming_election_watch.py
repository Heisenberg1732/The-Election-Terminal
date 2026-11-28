"""Public-source discovery for elections whose production returns are unpublished.

This is NOT a substitute for a results adapter. A reachable page or a new link
does not prove live coverage. No numbers discovered here enter election maps.
Health and candidate public links are available at /api/ops/upcoming-elections.
No credentials, paid endpoints, browser-security changes or AI calls are used.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
import requests

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[2]
STATUS_PATH = ROOT / "data/upcoming_election_sources.json"
LOGGER = logging.getLogger(__name__)
MAX_BYTES = 2_000_000
HOSTS = frozenset(
    {"www.vec.vic.gov.au", "nec.gov.ss", "www.nec.gov.ss", "infoelectoral.interior.gob.es", "www.interior.gob.es", "www.rtve.es", "resultados-elecciones.rtve.es", "voterportal.sos.la.gov"}
)
SOURCES = {
    "victoria": {"date": "2026-11-28", "adapter": "Public VEC 2026 Assembly and Council HTML adapter; automatic updater", "urls": ["https://www.vec.vic.gov.au/results/state-election-results"]},
    "spain": {
        "date": "2026-11-29",
        "adapter": "Public RTVE 2026 Congress/Senate JSON adapter; automatic results updater",
        "urls": [
            "https://infoelectoral.interior.gob.es/es/proceso-electoral/preguntas-frecuentes/resultados-electorales/",
            "https://www.rtve.es/noticias/elecciones/generales/",
            "https://resultados-elecciones.rtve.es/",
        ],
    },
    "louisiana": {
        "date": "2026-12-12",
        "adapter": "Date-scoped SOS JSON; December publication pending",
        "urls": ["https://voterportal.sos.la.gov/ElectionResults/ElectionResults/Data?blob=ElectionDates.htm"],
    },
    "southsudan": {
        "date": "2026-12-22",
        "adapter": "Missing NEC production results protocol and polling hours",
        "urls": ["https://nec.gov.ss/", "https://nec.gov.ss/frequently-asked-questions/", "https://nec.gov.ss/press-statement-on-false-reports-about-voter-registration/"],
    },
}


def allowed(url):
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname in HOSTS and p.port in (None, 443) and not p.username and not p.password


def fetch_public(url, previous):
    """Bounded, conditional public GET; validate each redirect before fetching."""
    headers = {"User-Agent": "TheElectionTerminal/1.0 (public election source monitor)"}
    for key, field in [("ETag", "etag"), ("Last-Modified", "lastModified")]:
        if previous.get(field):
            headers["If-None-Match" if key == "ETag" else "If-Modified-Since"] = previous[field]
    for _ in range(4):
        if not allowed(url):
            raise ValueError("Unreviewed source host or URL")
        with requests.get(url, headers=headers, timeout=(4, 10), stream=True, allow_redirects=False) as response:
            if response.status_code in {301, 302, 303, 307, 308}:
                url = urljoin(url, response.headers["Location"])
                headers = {"User-Agent": headers["User-Agent"]}
                continue
            if response.status_code == 304:
                return {"notModified": True}
            response.raise_for_status()
            chunks = []
            size = 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("Public source exceeds discovery size limit")
                chunks.append(chunk)
            raw = b"".join(chunks)
            # requests' guessed ISO-8859-1 default corrupts Spanish UTF-8 links.
            encoding = response.encoding if response.encoding and response.encoding.lower() != "iso-8859-1" else "utf-8"
            return {
                "url": url,
                "text": raw.decode(encoding, errors="replace"),
                "hash": hashlib.sha256(raw).hexdigest(),
                "etag": response.headers.get("ETag"),
                "lastModified": response.headers.get("Last-Modified"),
            }
    raise ValueError("Too many public source redirects")


def inspect_links(page_url, text, event):
    """Candidate links only; even date-matching links need protocol review."""
    soup = BeautifulSoup(text, "html.parser")
    found = {}
    for a in soup.find_all("a", href=True):
        url = urljoin(page_url, a["href"]).split("#")[0]
        label = " ".join(a.stripped_strings)
        if not allowed(url):
            continue
        if event == "victoria":
            match = re.fullmatch(r"/results/(?:state-election-results/2026-state-election(?:-results)?|2026-results(?:/district-election-page)?)/?", urlsplit(url).path)
        else:
            match = re.search(r"result|tally|escrutin|polling.*hour|voting.*hour", label + " " + url, re.I)
        if match and url != page_url:
            found[url] = {"url": url, "label": label[:250], "dateVerified": False, "status": "needs_protocol_and_election_date_review"}
    return list(found.values())[:100]


def read_status(path=None):
    target = Path(path or STATUS_PATH)
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"checkedAt": None, "events": {}, "note": "Source monitor has not completed a check yet."}


def run_once(*, fetcher=None, path=None, now=None):
    fetcher = fetcher or fetch_public
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    target = Path(path or STATUS_PATH)
    previous = read_status(target)

    def check(item):
        event, url = item
        old = previous.get("events", {}).get(event, {}).get("sources", {}).get(url, {})
        row = {**old, "checkedAt": stamp}
        try:
            response = fetcher(url, old)
            if response.get("notModified"):
                if not old.get("lastSuccessAt"):
                    raise ValueError("304 without a previous verified response")
            else:
                row.update({k: response.get(k) for k in ("hash", "etag", "lastModified")})
                row["links"] = inspect_links(response["url"], response["text"], event)
                if old.get("hash") != row["hash"]:
                    row["changedAt"] = stamp
                if event == "louisiana":
                    from app.services.louisiana_results import items

                    data = json.loads(response["text"])
                    entries = items(data["Dates"]["Date"])
                    row["electionListed"] = any(datetime.strptime(r["ElectionDate"], "%m/%d/%Y").date().isoformat() == SOURCES[event]["date"] for r in entries)
            row.update(lastSuccessAt=stamp, reachable=True, error=None)
        except Exception as exc:
            row.update(reachable=False, error=f"{type(exc).__name__}: {str(exc)[:220]}")
            # Prior good evidence is retained, explicitly stale/unreachable.
        return event, url, row

    entries = [(event, url) for event, config in SOURCES.items() for url in config["urls"]]
    report = {"checkedAt": stamp, "publicOnly": True, "resultsIngestedByMonitor": False, "events": {}}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for event, url, row in pool.map(check, entries):
            block = report["events"].setdefault(event, {"electionDate": SOURCES[event]["date"], "adapter": SOURCES[event]["adapter"], "liveReadyVerified": False, "sources": {}})
            block["sources"][url] = row
    for event, block in report["events"].items():
        rows = list(block["sources"].values())
        if not any(r["reachable"] for r in rows):
            block["status"] = "public_sources_unreachable"
        elif event == "louisiana":
            block["status"] = "date_listed_verify_roster" if rows[0].get("electionListed") else "awaiting_date_scoped_publication"
        elif event == "spain":
            block["status"] = "public_adapter_configured"
        elif event == "victoria":
            block["status"] = "page_found_verify_2026_format" if rows[0].get("links") else "awaiting_2026_public_results_page"
        else:
            block["status"] = "results_adapter_required"
        if event == "southsudan":
            block.update(pollCloseLocal=None, pollCloseTimezone="Africa/Juba", pollCloseStatus="unverified_no_published_hours_found")
        before = previous.get("events", {}).get(event, {})
        if before.get("status") != block["status"]:
            LOGGER.warning("Upcoming election %s: %s (not a live-results readiness assertion)", event, block["status"])
    atomic_write_json(target, report)
    return report


def interval(now):
    # Continue through post-election counting; discovery is separate from the
    # faster existing result ingesters, and cannot change election dates/hours.
    active = any(-14 <= (datetime.fromisoformat(config["date"]).date() - now.date()).days <= 2 for config in SOURCES.values())
    return timedelta(minutes=5 if active else 60)


async def run_forever():
    from app.services.job_registry import jobs

    while True:
        seconds = interval(datetime.now(timezone.utc)).total_seconds()
        await jobs.to_thread("upcoming_election_sources", run_once)
        jobs.beat("upcoming_election_sources", next_in_seconds=seconds)
        await asyncio.sleep(seconds)


if __name__ == "__main__":
    print(json.dumps(run_once(), indent=2))
