"""Official Israel local-return transports and bounded election-night fallback.

Discover exports from public page links/CKAN metadata, never invented API paths.
An inaccessible source is recorded and cooled down; it does not erase results.
Browser CSV captures and explicitly registered exports use the same strict parser.
No authentication, CAPTCHA evasion, or paid feed is involved.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from dataclasses import replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.services import israel_cec_client as cec
from app.services import israel_civicapi as civic
from ingestion import israel_cec_import as imp

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "data" / "israel_cec_sources.json"
_cooldowns: dict[str, tuple[float, int]] = {}


class SourceUnavailable(RuntimeError):
    pass


def official_url(url: str) -> bool:
    try:
        if any(ord(c) < 32 for c in url):
            return False
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return (parsed.scheme == "https" and not parsed.username and not parsed.password
                and parsed.port in (None, 443)
                and any(host == s or host.endswith("." + s) for s in ("bechirot.gov.il", "data.gov.il")))
    except ValueError:
        return False


def election_url(url: str, number: int) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return official_url(url) and bool(re.search(rf"(?:^|-)(?:votes|media){number}\.bechirot\.gov\.il$", host))


async def _get(client: httpx.AsyncClient, url: str, **params) -> httpx.Response:
    """Limited redirects/body/time, with per-request backoff and Retry-After."""
    if not official_url(url):
        raise SourceUnavailable("not an official HTTPS download URL")
    key = url + "?" + urlencode(sorted(params.items()))
    until, failures = _cooldowns.get(key, (0.0, 0))
    if until > time.monotonic():
        raise SourceUnavailable("source is cooling down after an earlier access failure")
    retry_after = 0.0
    try:
        for _ in range(4):
            async with client.stream("GET", url, params=params, follow_redirects=False, timeout=12) as response:
                if response.is_redirect:
                    url = urljoin(str(response.url), response.headers.get("location", ""))
                    params = {}
                    if not official_url(url):
                        raise SourceUnavailable("redirect left the official download hosts")
                    continue
                if response.status_code == 429:
                    value = response.headers.get("retry-after", "")
                    try:
                        retry_after = float(value)
                    except ValueError:
                        try:
                            retry_after = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
                        except (ValueError, TypeError):
                            pass
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > imp.MAX_BYTES:
                        raise SourceUnavailable("download exceeds size limit")
                _cooldowns.pop(key, None)
                # aiter_bytes() already decoded HTTP compression. Carrying the
                # original Content-Encoding into a new response decodes twice.
                headers = {k: v for k, v in response.headers.items() if k.lower() not in ("content-encoding", "content-length")}
                return httpx.Response(response.status_code, headers=headers, content=bytes(body), request=response.request)
        raise SourceUnavailable("too many download redirects")
    except (httpx.HTTPError, SourceUnavailable) as exc:
        failures = min(failures + 1, 8)
        _cooldowns[key] = (time.monotonic() + max(min(retry_after, 86400), min(60 * 2 ** (failures - 1), 900)), failures)
        detail = str(exc).split("\n")[0] or f"{type(exc).__name__}: {url}"
        raise SourceUnavailable(detail[:240]) from exc


async def _api(client: httpx.AsyncClient, action: str, **params) -> dict:
    response = await _get(client, f"{cec.CKAN_BASE}/{action}", **params)
    try:
        value = response.json()
        if not value.get("success") or not isinstance(value.get("result"), dict):
            raise ValueError("missing successful result object")
        return value["result"]
    except (ValueError, AttributeError) as exc:
        raise cec.CecSchemaError(f"{action}: expected CKAN JSON, received an error/challenge or changed schema") from exc


def matching_resources(resources: list[dict], number: int) -> list[dict]:
    marker = re.compile(rf"ה[-־–\s]*{number}(?!\d)")
    found = []
    for resource in resources:
        name = str(resource.get("name") or "")
        if not marker.search(name) or "לפי" not in name:
            continue
        if "ישובים" in name or "יישובים" in name:
            found.append({**resource, "grain": "locality"})
        elif "קלפיות" in name:
            found.append({**resource, "grain": "station"})
    return sorted(found, key=lambda r: r["grain"] != "locality")


async def _datastore(client: httpx.AsyncClient, resource_id: str) -> list[dict]:
    records, expected = [], None
    for offset in range(0, cec.MAX_PAGES * 1000, 1000):
        result = await _api(client, "datastore_search", resource_id=resource_id, limit=1000, offset=offset)
        rows, total = result.get("records"), result.get("total")
        if not isinstance(rows, list) or not isinstance(total, int) or isinstance(total, bool) or total < 0:
            raise cec.CecSchemaError("datastore lacks records/total")
        if expected is not None and total != expected:
            raise cec.CecSchemaError("datastore changed size during pagination; retry a coherent snapshot")
        expected = total
        records.extend(rows)
        if len(records) > total:
            raise cec.CecSchemaError("datastore returned more records than advertised")
        if len(records) == total:
            return records
        if len(rows) < 1000:
            raise cec.CecSchemaError("datastore returned an incomplete snapshot")
    raise cec.CecSchemaError("datastore exceeds bounded page limit")


def _summary(rows: list[dict], number: int, info: dict, letters: dict | None = None) -> cec.LiveNationalSummary | None:
    localities = imp.parse_export_rows(rows)
    if not localities or not sum(loc.valid_votes for loc in localities):
        return None
    info = {"election": number, "electionVerified": True, "retrievedAt": datetime.now(timezone.utc).isoformat(),
            "asOf": None, **info}
    if "sha256" not in info:
        info["sha256"] = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return replace(cec.summarize_national(localities, letters, number), source_info=info)


async def fetch_ckan_summary(number: int, client: httpx.AsyncClient | None = None) -> cec.LiveNationalSummary | None:
    if client is None:
        async with httpx.AsyncClient(headers={"User-Agent": "TheElectionTerminal/1.0"}) as owned:
            return await fetch_ckan_summary(number, owned)
    package = await _api(client, "package_show", id=cec.VOTES_PACKAGE_ID)
    resources = matching_resources(package.get("resources", []), number)
    errors = []
    for resource in resources:
        methods = (["datastore"] if resource.get("datastore_active") else []) + (["export"] if resource.get("url") else [])
        for method in methods:
            try:
                if method == "datastore":
                    rows = await _datastore(client, resource["id"])
                else:
                    response = await _get(client, resource["url"])
                    rows = await asyncio.to_thread(imp.read_export_bytes, response.content, urlparse(resource["url"]).path)
                info = {"method": f"ckan_{method}", "sourceUrl": resource.get("url") or f"{cec.CKAN_BASE}/datastore_search?resource_id={resource['id']}", "resourceId": resource["id"],
                        "grain": resource["grain"], "resourceModified": resource.get("last_modified"), "publicationFrequency": resource.get("Frequency")}
                summary = await asyncio.to_thread(_summary, rows, number, info)
                if summary is None:
                    continue
                # A separately missing candidate-list resource must not discard counts.
                try:
                    candidates = await _api(client, "package_show", id=cec.CANDIDATES_PACKAGE_ID)
                    marker = re.compile(rf"ה[-־–\s]*{number}(?!\d)")
                    candidate = next((r for r in candidates.get("resources", []) if marker.search(r.get("name", "")) and r.get("datastore_active")), None)
                    candidate_rows = await _datastore(client, candidate["id"]) if candidate else []
                    letters = {r["אותיות"].strip(): r["שם הרשימה"].strip() for r in candidate_rows if r.get("אותיות") and r.get("שם הרשימה")}
                except (SourceUnavailable, cec.CecSchemaError, KeyError, ValueError):
                    letters = None
                return replace(cec.summarize_national(list(summary.localities), letters, number), source_info=summary.source_info)
            except (SourceUnavailable, cec.CecSchemaError, KeyError, ValueError) as exc:
                errors.append(str(exc))
    if errors:
        raise SourceUnavailable("; ".join(errors)[:500])
    return None


def export_links(html: str, page_url: str) -> list[str]:
    found = []
    for link in BeautifulSoup(html, "html.parser").select("a[href]"):
        url = urljoin(page_url, link["href"])
        if official_url(url) and re.search(r"\.(?:csv|xlsx)(?:$|[?#])", url, re.I) and url not in found:
            found.append(url)
    return found[:8]


def _check_election_host(url: str, number: int) -> None:
    host = urlparse(url).hostname or ""
    match = re.search(r"(?:votes|media)(\d+)\.bechirot\.gov\.il$", host)
    if match and int(match.group(1)) != number:
        raise cec.CecSchemaError("download URL identifies a different Knesset election")


def configured_exports(number: int) -> list[str]:
    urls = []
    if CONFIG.exists():
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        if config.get("election") != number:
            raise cec.CecSchemaError("CEC download configuration belongs to a different election")
        urls.extend(config.get("exportUrls", []))
    # An exact public download URL copied from the real browser request.
    urls.extend(u.strip() for u in os.environ.get("ISRAEL_CEC_EXPORT_URLS", "").splitlines() if u.strip())
    if not urls:
        # Learn the actual export address from an explicitly registered browser
        # download; this is evidence of a URL, not a promise it is reachable here.
        manifest = imp._manifest(imp.MANUAL_DIR) or {"files": {}}
        for info in manifest["files"].values():
            url = info.get("sourceUrl", "")
            if info.get("election") == number and info.get("electionVerified") and official_url(url) and re.search(r"\.(csv|xlsx)(?:$|[?#])", url, re.I):
                urls.append(url)
    if not all(isinstance(u, str) and official_url(u) for u in urls):
        raise cec.CecSchemaError("CEC exports must be official HTTPS URLs")
    for url in urls:
        _check_election_host(url, number)
    return list(dict.fromkeys(urls))[:8]


def _last_modified(response: httpx.Response) -> str | None:
    try:
        value = parsedate_to_datetime(response.headers.get("last-modified", ""))
        if value.utcoffset() is not None and value <= datetime.now(timezone.utc):
            return value.astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError):
        pass
    return None


async def fetch_website_summary(number: int, client: httpx.AsyncClient | None = None) -> cec.LiveNationalSummary | None:
    if client is None:
        async with httpx.AsyncClient(headers={"User-Agent": "TheElectionTerminal/1.0"}) as owned:
            return await fetch_website_summary(number, owned)
    urls = configured_exports(number)
    errors = []
    if not urls:
        # These are public navigation entry points, not guessed result endpoints.
        for page in (f"https://votes{number}.bechirot.gov.il/", f"https://cdn-votes{number}.bechirot.gov.il/cityresults?lang=he"):
            try:
                response = await _get(client, page)
                urls.extend(export_links(response.text, str(response.url)))
            except (SourceUnavailable, ValueError) as exc:
                errors.append(str(exc))
    for url in list(dict.fromkeys(urls))[:8]:
        try:
            _check_election_host(url, number)
            response = await _get(client, url)
            rows = await asyncio.to_thread(imp.read_export_bytes, response.content, urlparse(url).path)
            summary = await asyncio.to_thread(_summary, rows, number, {"method": "website_export", "sourceUrl": url,
                "asOf": _last_modified(response), "asOfBasis": "HTTP Last-Modified" if _last_modified(response) else None,
                "sha256": hashlib.sha256(response.content).hexdigest(), "grain": "station" if rows and imp.STATION_COLUMN in rows[0] else "locality"})
            if summary:
                return summary
        except (SourceUnavailable, cec.CecSchemaError, ValueError) as exc:
            errors.append(str(exc))
    if errors:
        raise SourceUnavailable("; ".join(errors)[:500])
    return None


def load_relay_summary(number: int, directory: Path | None = None) -> cec.LiveNationalSummary | None:
    """Only a verified current-election CSV response is promoted, never generic JSON/HTML."""
    from ingestion import israel_cec_relay as relay

    directory = directory or relay.RELAY_DIR
    for path in sorted(directory.glob("*.json"), reverse=True)[:relay.MAX_FILES]:
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            url = entry.get("url", "")
            if entry.get("captureVerified") is not True or entry.get("status") != 200 or not election_url(url, number) or not urlparse(url).path.lower().endswith(".csv"):
                continue
            rows = imp.read_export_bytes(entry["body"].encode("utf-8"))
            captured = datetime.strptime(entry["capturedAt"], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc).isoformat()
            summary = _summary(rows, number, {"method": "browser_capture", "sourceUrl": url, "retrievedAt": captured,
                "asOf": imp.parse_timestamp(entry.get("sourceAsOf")).isoformat() if entry.get("sourceAsOf") else None,
                "grain": "station" if rows and imp.STATION_COLUMN in rows[0] else "locality"})
            if summary:
                return summary
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def with_party_names(summary: cec.LiveNationalSummary, wikitext: str) -> cec.LiveNationalSummary:
    if summary.source_info.get("method") == "civicapi":
        return summary  # already named parties and regional counts, not CEC locality rows
    # Official symbols take precedence, while Wikipedia fills a missing roster.
    letters = {**imp.parse_list_symbols(wikitext), **dict(summary.party_letters)}
    return replace(cec.summarize_national(list(summary.localities), letters, summary.knesset_number), source_info=summary.source_info)


async def collect(number: int, wikitext: str) -> tuple[cec.LiveNationalSummary | None, list[dict]]:
    attempts, candidates = [], []
    results = await asyncio.gather(cec.fetch_live_national_summary(number), fetch_website_summary(number),
        asyncio.to_thread(imp.load_manual_summary, wikitext, imp.MANUAL_DIR, number),
        asyncio.to_thread(load_relay_summary, number), civic.fetch_summary(number), return_exceptions=True)
    for label, result in zip(("government_open_data", "official_download", "manual_export", "browser_capture", "civicapi"), results):
        if isinstance(result, Exception):
            attempts.append({"method": label, "status": "unavailable", "detail": (str(result) or type(result).__name__)[:500]})        # a timeout has an empty message: name its type
        elif result is None:
            attempts.append({"method": label, "status": "no_current_returns"})
        elif label == "manual_export" and not (result.source_info.get("manifest") and
                result.source_info.get("electionVerified") and official_url(result.source_info.get("sourceUrl", ""))):
            attempts.append({"method": label, "status": "needs_election_confirmation", "detail": "Register the export with its election and source URL first."})
        else:
            result = with_party_names(result, wikitext)
            candidates.append(result)
            attempts.append({"method": label, "status": "validated", "validVotes": result.valid_votes})
    if not candidates:
        return None, attempts
    # Source timestamps are preferable to fetch/import times, and are never
    # invented from a browser download's filesystem modification timestamp.
    # A count only grows as ballots are counted, so the snapshot holding the most valid votes is the newest even when another source stamps its snapshot with a time and this one (a downloaded official
    # file) has none; ties fall back to the source's own time, then to when it was retrieved.
    candidates.sort(key=lambda s: (s.valid_votes, imp.parse_timestamp(s.source_info.get("asOf")) or datetime.min.replace(tzinfo=timezone.utc),
        imp.parse_timestamp(s.source_info.get("retrievedAt")) or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
    return candidates[0], attempts


def older_than_published(summary: cec.LiveNationalSummary, previous: dict | None) -> bool:
    old = ((previous or {}).get("sources") or {}).get("cecSourceInfo") or {}
    if not old:
        return False
    new = summary.source_info
    if old.get("sha256") and old["sha256"] == new.get("sha256"):
        return False
    published = ((previous or {}).get("turnout") or {}).get("validVotes")
    if published and summary.valid_votes > published:
        return False                                   # more votes counted than the published count: newer, whatever times the two sources carry
    prior, current = imp.parse_timestamp(old.get("asOf")), imp.parse_timestamp(new.get("asOf"))
    if prior:
        return current is None or current < prior
    if new.get("method") in ("manual", "browser_capture"):
        before, after = imp.parse_timestamp(old.get("retrievedAt")), imp.parse_timestamp(new.get("retrievedAt"))
        return bool(before and (after is None or after < before))
    return False
