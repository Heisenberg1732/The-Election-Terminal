"""Every-two-days official-source research, isolated from the server and result writers.

No AI is involved: it is plain HTTP (conditional requests, at most ``max_requests``
per run) and a read-only database, so a run costs nothing but a few minutes of
bandwidth. Each run also writes ``new_since_last_run.json``/``.md``: only the
documents and pages that appeared or changed since the previous run.

The election database is opened read-only. Findings are a review queue, never
automatically treated as votes. District applicability must be verified before
the task may declare complete coverage and stop.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
from urllib.parse import urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "scripts/municipal_weekly_sources.json"
EASTERN = ZoneInfo("America/New_York")
TASK_NAME = "Election Terminal - Municipality Data Check (every 2 days)"
OLD_TASK_NAMES = ("Election Terminal - Weekly Municipality Coverage",)
SLOT_DAYS = 2
SLOT_ANCHOR = datetime(2026, 12, 16, 3, 0, tzinfo=EASTERN)  # a 03:00 Eastern date; slots follow every SLOT_DAYS
DISTRICT_OFFICES = {"HOUSE", "HOUSE_SPECIAL", "STATE_LEG_UPPER", "STATE_LEG_LOWER", "STATE_HOUSE"}
OFFICES = DISTRICT_OFFICES | {"SENATE", "SENATE_SPECIAL", "GOVERNOR", "LIEUTENANT_GOVERNOR",
    "ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "OTHER_STATEWIDE", "BALLOT_MEASURE"}
RESULT_WORDS = re.compile(r"election|result|precinct|canvass|municipal|statement.of.votes|\bsov\b", re.I)
DOCUMENT = re.compile(r"\.(?:pdf|csv|xlsx?|zip|txt|xml)(?:$|[?#])|DocumentCenter/View/|/getmedia/", re.I)
VENDORS = {"results.enr.clarityelections.com", "www.livevoterturnout.com", "app.enhancedvoting.com"}


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".weekly-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def exclusive_lock(path):
    """OS-owned lock: automatically released after crashes, without stale PID files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def check_slot(now):
    """The 03:00 Eastern boundary (every SLOT_DAYS days from SLOT_ANCHOR) that most recently passed."""
    local = now.astimezone(EASTERN)
    # Count calendar days, not 24-hour spans, so daylight saving never shifts a slot.
    today = local.date()
    if local.hour < 3:
        today -= timedelta(days=1)
    days = (today - SLOT_ANCHOR.date()).days
    slot_date = SLOT_ANCHOR.date() + timedelta(days=(days // SLOT_DAYS) * SLOT_DAYS)
    return datetime.combine(slot_date, SLOT_ANCHOR.timetz()).replace(tzinfo=EASTERN).isoformat()


weekly_slot = check_slot  # earlier name


def public_url(url):
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
            return None
        if "." not in host or host.endswith((".local", ".localhost")):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))
    except ValueError:
        return None


def race_signature(race, candidates):
    return hashlib.sha256(json.dumps([race, sorted(candidates)], sort_keys=True).encode()).hexdigest()


def coverage(root, config, reviews):
    """Check full candidate batches and race-specific scope, not just any result."""
    states = config["states"]
    geographies = {}
    problems = []
    for state in states:
        path = root / "data/municipal_geo" / f"{state}.json"
        if not path.exists():
            problems.append(f"Missing municipality boundaries: {state}")
            continue
        features = read_json(path, {})["features"]
        geographies[state] = {f["properties"]["fips"]: f["properties"] for f in features}
        if not geographies[state]:
            problems.append(f"Empty municipality boundaries: {state}")
    database = (root / config.get("database", "data/election.db")).resolve()
    slots = ",".join("?" for _ in states)
    year = int(config["year"])
    sql = f"""SELECT r.id, o.state_fips, o.type, o.district, r.election_type,
                     r.party, r.election_date, r.is_runoff
              FROM races r JOIN offices o ON o.id=r.office_id
              WHERE o.state_fips IN ({slots}) AND r.election_date >= ? AND r.election_date < ?
                AND r.election_type IN ('PRIMARY','GENERAL')"""
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=10) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")  # one consistent snapshot, released before any network requests
        races = [dict(zip(["id", "state", "office", "district", "stage", "party", "date", "runoff"], r))
                 for r in db.execute(sql, [*states, f"{year}-01-01", f"{year+1}-01-01"]) if r[2] in OFFICES]
        ids = {r["id"] for r in races}
        candidates = {rid: set() for rid in ids}
        for cid, rid, withdrawn in db.execute("SELECT id,race_id,withdrawn FROM candidates"):
            if rid in ids and not withdrawn:
                candidates[rid].add(cid)
        batches = {}
        query = f"""SELECT m.race_id,m.municipality_geoid,m.timestamp,m.source_name,
                           m.candidate_id,m.votes,m.pct_reporting,m.source_url
                    FROM municipal_snapshots m JOIN races r ON r.id=m.race_id
                    JOIN offices o ON o.id=r.office_id
                    WHERE o.state_fips IN ({slots}) AND r.election_date >= ? AND r.election_date < ?
                    ORDER BY m.race_id,m.municipality_geoid,m.timestamp DESC,m.id DESC"""
        for rid, geoid, timestamp, source, cid, votes, reporting, url in db.execute(
                query, [*states, f"{year}-01-01", f"{year+1}-01-01"]):
            if rid not in ids:
                continue
            batch = batches.setdefault((rid, geoid), {"tip": (timestamp, source), "candidates": {}, "invalid": False})
            if batch["tip"] != (timestamp, source) or cid in batch["candidates"]:
                continue
            good = (isinstance(votes, int) and votes >= 0 and reporting is not None and reporting >= 1
                    and bool(source) and bool(public_url(url or "")))
            batch["candidates"][cid] = good
            batch["invalid"] |= not good
    good_pairs = {key for key, batch in batches.items() if not batch["invalid"]
                  and candidates[key[0]] and candidates[key[0]].issubset(batch["candidates"])}
    any_pairs = set(batches)
    state_rows = {}
    race_lookup = {r["id"]: r for r in races}
    for state, abbr in states.items():
        units = geographies.get(state, {})
        stage_sets = {stage: {g for rid, g in any_pairs if
            race_lookup[rid]["state"] == state and race_lookup[rid]["stage"] == stage}
            for stage in ("PRIMARY", "GENERAL")}
        state_rows[state] = {"state": abbr, "municipalities": len(units),
                            "with_any_results": {s: len(gs & units.keys()) for s, gs in stage_sets.items()}}
    race_rows = []
    pending_counties = {p["county_fips"] for units in geographies.values() for p in units.values()}
    for race in races:
        rid = race["id"]
        units = geographies.get(race["state"], {})
        signature = race_signature(race, list(candidates[rid]))
        row = {**race, "race_signature": signature}
        if race["office"] in DISTRICT_OFFICES:
            review = reviews.get("races", {}).get(str(rid), {})
            scope = review.get("municipality_geoids")
            if (review.get("race_signature") != signature or not isinstance(scope, list)
                    or not scope or not set(scope).issubset(units)
                    or not review.get("reviewed_at")
                    or not any(public_url(u) for u in review.get("evidence_urls", []))):
                row["status"] = "district_applicability_needs_verification"
                row["missing_scope"] = True
                race_rows.append(row)
                continue
            required = set(scope)
        else:
            required = set(units)
        missing = sorted(g for g in required if (rid, g) not in good_pairs)
        row.update(status="missing_results" if missing or not candidates[rid] else "covered",
                   required_municipalities=len(required), missing_municipalities=len(missing),
                   missing_sample=missing[:20])
        if not candidates[rid]:
            row["status"] = "candidate_roster_missing"
        race_rows.append(row)
    for state in states:
        if not any(r["state"] == state for r in races):
            problems.append(f"No in-scope races: {state}")
    complete = bool(race_rows) and not problems and all(r["status"] == "covered" for r in race_rows)
    # A county stays in the search until ALL races are covered; even a fully
    # covered municipality in one contest cannot stop its other searches.
    if complete:
        pending_counties.clear()
    return {"complete": complete, "year": year, "states": state_rows, "problems": problems,
            "races": race_rows, "pending_counties": sorted(pending_counties),
            "note": "Any-result counts are informational, not a completion test. No votes are estimated."}


def source_seeds(root, config, pending_counties):
    """Reuse researched authority links without rewriting another agent's registry."""
    seeds = [dict(s) for s in config["sources"] if not s.get("county_fips") or s["county_fips"] in pending_counties]
    existing = read_json(root / "ingestion/municipal_results_sources_2026.json", {}).get("states", {})
    for state in existing.values():
        for county in state.get("counties", []):
            fips = county.get("countyFips", "")
            if fips not in pending_counties:
                continue
            if url := public_url(county.get("officialGeneralEntrypoint", "")):
                seeds.append({"county_fips": fips, "url": url, "kind": "page"})
    inventory = read_json(root / "output/research/municipal_county_search_2026-11-17/county_inventory.json", [])
    for county in inventory:
        fips = county.get("county_fips")
        if fips not in pending_counties:
            continue
        for source in county.get("sources", []):
            for field in ("authority_url", "url"):
                if url := public_url(source.get(field) or ""):
                    seeds.append({"county_fips": fips, "url": url, "kind": "page"})
            if source.get("platform") == "clarity":
                for event in source.get("events", []):
                    if str(config["year"]) in str(event.get("date")):
                        seeds.append({"county_fips": fips, "kind": "page", "url":
                            f'https://results.enr.clarityelections.com/{county["state"]}/{source["slug"]}/{event["id"]}/'})
    # Previously researched government-domain county leads provide a wider
    # county-by-county watch list. A search batch is NOT county attribution:
    # retain its candidate counties and require review before any import.
    index = read_json(root / "output/research/municipal_county_search_2026-11-17/web_index.json", [])
    for batch in index:
        counties = [c["fips"] for c in batch.get("batch", []) if c.get("fips") in pending_counties]
        if not counties:
            continue
        for link in batch.get("links", []):
            url = public_url(link.get("url", ""))
            if not url or not urlsplit(url).hostname.endswith(".gov"):
                continue
            label = link.get("title", "")
            years = set(re.findall(r"\b(?:19|20)\d{2}\b", label + " " + url.replace("_", " ")))
            if (years and str(config["year"]) not in years) or not RESULT_WORDS.search(label + " " + url):
                continue
            seeds.append({"url": url, "county_candidates": counties,
                          "discovery_basis": "government-domain search lead; county attribution unverified",
                          "kind": "document" if DOCUMENT.search(url) else "page"})
    unique = {}
    for seed in seeds:
        if url := public_url(seed["url"]):
            seed["url"] = url
            # Preserve explicit researched county attribution over a later,
            # unverified government-domain search lead for the same URL.
            if url not in unique or (seed.get("county_fips") and not unique[url].get("county_fips")):
                unique[url] = seed
            event = re.match(r"(https://results\.enr\.clarityelections\.com/[^/]+/[^/]+/\d+)/?", url)
            if event:
                marker = event[1] + "/current_ver.txt"
                if marker not in unique or (seed.get("county_fips") and not unique[marker].get("county_fips")):
                    unique[marker] = {**seed, "url": marker, "kind": "version"}
    return list(unique.values())


def other_year_only(label, url, year):
    """True when the text names a year and it is not the one being watched."""
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", label + " " + url.replace("_", " ")))
    return bool(years) and str(year) not in years


def discover_links(body, base, year):
    links = []
    for anchor in BeautifulSoup(body, "html.parser").select("a[href]"):
        url = public_url(urljoin(base, anchor["href"]))
        label = anchor.get_text(" ", strip=True)
        if not url or not RESULT_WORDS.search(label + " " + url):
            continue
        years = set(re.findall(r"\b(?:19|20)\d{2}\b", label + " " + url.replace("_", " ")))
        if years and str(year) not in years:
            continue
        links.append({"url": url, "label": label[:250], "document": bool(DOCUMENT.search(url))})
    return links


@contextmanager
def public_stream(client, url, headers):
    for _ in range(6):
        with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                target = public_url(urljoin(url, response.headers.get("location", "")))
                old_host = urlsplit(url).hostname.removeprefix("www.")
                new_host = urlsplit(target).hostname.removeprefix("www.") if target else ""
                if not target or old_host != new_host:
                    raise ValueError("Cross-authority or non-public redirect requires source review")
                url = target
                continue
            yield response
            return
    raise ValueError("Too many source redirects")


def check_source(client, seed, previous, year):
    url = seed["url"]
    headers = {}
    if previous.get("etag"):
        headers["If-None-Match"] = previous["etag"]
    if previous.get("last_modified"):
        headers["If-Modified-Since"] = previous["last_modified"]
    # GETs are bounded; never follow a server redirect to an unreviewed host.
    with public_stream(client, url, headers) as response:
        if response.status_code == 304:
            if not previous.get("sha256"):
                raise ValueError("304 without a previous successful fetch")
            return {**previous, "status": "unchanged", "http_status": 304}
        response.raise_for_status()
        payload = bytearray()
        for chunk in response.iter_bytes():
            payload.extend(chunk)
            if len(payload) > 20 * 1024 * 1024:
                raise ValueError("Source exceeds the 20 MB research download limit; review manually")
        body = bytes(payload)
        content_type = response.headers.get("content-type", "")
        is_html = "html" in content_type or body.lstrip().lower().startswith((b"<!doctype html", b"<html"))
        # A blocked page is not an updated set of election results.
        if is_html and (DOCUMENT.search(url) or seed.get("kind") == "version"):
            raise ValueError("Expected a document/feed but received an HTML page")
        if is_html and re.search(rb"verify.{0,30}(?:robot|human)|access denied|request blocked", body[:50000], re.I):
            raise ValueError("Official site access challenge; no security bypass attempted")
        digest = hashlib.sha256(body).hexdigest()
        item = {**seed, "http_status": response.status_code, "sha256": digest,
                "status": "unchanged" if previous.get("sha256") == digest else "new_or_changed",
                "etag": response.headers.get("etag"), "last_modified": response.headers.get("last-modified"),
                "links": discover_links(body, str(response.url), year) if is_html else []}
        if seed.get("kind") == "version":
            version = body.decode().strip()
            if not version.isdigit():
                raise ValueError("Invalid Clarity version marker")
            base = url.rsplit("/", 1)[0] + "/" + version
            item["links"] = [{"url": base + tail, "label": "Detailed results feed; validate election date and geography before import", "document": True}
                             for tail in ("/json/details.json", "/json/en/summary.json", "/reports/detailxml.zip")]
        elif "elections.json" in url:
            data = json.loads(body)
            if isinstance(data, list):
                for event in data:
                    if str(year) in str(event.get("Date", "")) and str(event.get("EID", "")).isdigit():
                        item["links"].append({"url": url.rsplit("/", 1)[0] + "/" + str(event["EID"]) + "/",
                                               "label": str(event.get("ElectionName", "")), "document": False})
        return item


def research(config, seeds, previous, *, client=None, now=None):
    own_client = client is None
    client = client or httpx.Client(timeout=15, follow_redirects=False, headers={"User-Agent": "ElectionTerminal-MunicipalResearch/1.0"})
    now = now or datetime.now(timezone.utc)
    cache = dict(previous.get("sources", {}))
    findings = dict(previous.get("findings", {}))
    combined = {s["url"]: s for s in [*previous.get("deferred_sources", []), *seeds] if public_url(s["url"])}
    # The hand-picked sources (and the Clarity version marker of each) are asked on
    # every run; the long tail of discovered pages rotates, oldest check first.
    priority = set()
    for source in config.get("sources", []):
        priority.add(source["url"])
        event = re.match(r"(https://results\.enr\.clarityelections\.com/[^/]+/[^/]+/\d+)/?", source["url"])
        if event:
            priority.add(event[1] + "/current_ver.txt")
    queue = sorted(combined.values(), key=lambda s: (s["url"] not in priority, cache.get(s["url"], {}).get("checked_at", "")))
    visited = set()
    attempts = []
    fresh_documents = []
    limit = int(config.get("max_requests", 300))
    try:
        while queue and len(visited) < limit:
            seed = queue.pop(0)
            url = seed["url"]
            if url in visited:
                continue
            visited.add(url)
            known = cache.get(url, {}).get("sha256")
            try:
                result = check_source(client, seed, cache.get(url, {}), config["year"])
            except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                result = {**cache.get(url, {}), **seed, "status": "failed", "error": str(exc)[:350]}
            result["checked_at"] = now.isoformat()
            cache[url] = result
            attempts.append({"url": url, "county_fips": seed.get("county_fips"), "status": result["status"], "error": result.get("error"),
                             "changed": bool(known and result.get("sha256") and result["sha256"] != known)})
            if result["status"] == "failed":
                continue
            if result["status"] == "new_or_changed":
                key = hashlib.sha256(url.encode()).hexdigest()
                findings[key] = {**findings.get(key, {}), "url": url, "county_fips": seed.get("county_fips"),
                    "authority_page": url, "first_seen": findings.get(key, {}).get("first_seen", now.isoformat()),
                    "last_seen": now.isoformat(), "sha256": result["sha256"],
                    "status": "needs_validation_not_imported"}
            event = re.match(r"(https://results\.enr\.clarityelections\.com/[^/]+/[^/]+/\d+)/?", url)
            if event and seed.get("kind") != "version":
                queue.append({**seed, "url": event[1] + "/current_ver.txt", "kind": "version"})
            for link in result.get("links", []):
                target = link["url"]
                if other_year_only(link.get("label", ""), target, config["year"]):
                    continue  # links remembered from an earlier run may name another year
                if link["document"]:
                    key = hashlib.sha256(target.encode()).hexdigest()
                    if key not in findings:
                        fresh_documents.append({"url": target, "label": link.get("label", ""), "found_on": url,
                                                "county_fips": seed.get("county_fips")})
                    findings[key] = {**findings.get(key, {}), **link, "county_fips": seed.get("county_fips"),
                        "authority_page": url, "first_seen": findings.get(key, {}).get("first_seen", now.isoformat()),
                        "last_seen": now.isoformat(), "status": "needs_validation_not_imported"}
                # Follow only same-authority results pages or a vendor linked
                # by that authority. External documents stay in the review queue.
                host = urlsplit(target).hostname
                if int(seed.get("depth", 0)) < 2 and (host == urlsplit(url).hostname or host in VENDORS):
                    queue.append({**seed, "url": target, "depth": int(seed.get("depth", 0)) + 1,
                                  "kind": "document" if link["document"] else "page"})
    finally:
        if own_client:
            client.close()
    deferred = {s["url"]: s for s in queue if s["url"] not in visited}
    return {"sources": cache, "findings": findings, "attempts": attempts, "new_documents": fresh_documents,
            "deferred_requests": len(deferred), "deferred_sources": list(deferred.values())}


def write_change_report(output, now, result, config, checked):
    """What is new since the previous run, in a short readable file (the review queue holds everything)."""
    changed = [a for a in result["attempts"] if a.get("changed")]
    failed = [a for a in result["attempts"] if a["status"] == "failed"]
    report = {"checked_at": now.isoformat(), "requests": len(result["attempts"]),
              "new_documents": result.get("new_documents", []), "changed_pages": changed,
              "failed": failed, "manual_check": config.get("manual_check", []),
              "note": "Leads only, never imported automatically. Validate date, geography and sums before loading any totals."}
    write_json(output / "new_since_last_run.json", report)
    lines = [f"# Municipality data check, {now.astimezone(EASTERN):%Y-%m-%d %H:%M} Eastern", "",
             f"{len(result['attempts'])} requests; {len(report['new_documents'])} new documents; "
             f"{len(changed)} changed pages; {len(failed)} failed.", ""]
    if report["new_documents"]:
        lines += ["## New documents", *[f"- {d['label'] or d['url']}  \n  {d['url']}  (county {d['county_fips'] or '?'})"
                                          for d in report["new_documents"][:200]], ""]
    if changed:
        lines += ["## Changed pages", *[f"- {a['url']}" for a in changed[:200]], ""]
    lines += ["## Municipalities with any stored result (primary / general)",
              *[f"- {v['state']}: {v['with_any_results']['PRIMARY']} / {v['with_any_results']['GENERAL']} of {v['municipalities']}"
                for v in checked["states"].values()], ""]
    if report["manual_check"]:
        lines += ["## Sources that refuse automated requests: look by hand", *[f"- {m['state']}: {m['url']}" for m in report["manual_check"]], ""]
    (output / "new_since_last_run.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--coverage-only", action="store_true")
    parser.add_argument("--disable-task-on-complete", action="store_true")
    parser.add_argument("--max-requests", type=int)
    args = parser.parse_args(argv)
    config = read_json(args.config, {})
    output = ROOT / config["output"]
    now = datetime.now(timezone.utc)
    with exclusive_lock(output / "weekly.lock") as acquired:
        if not acquired:
            print("Municipal check already running")
            return 0
        state_path = output / "state.json"
        state = read_json(state_path, {})
        slot = check_slot(now)
        if args.scheduled and state.get("last_attempt_slot") == slot and not state.get("complete"):
            return 0
        if args.max_requests is not None:
            if args.max_requests < 1:
                parser.error("--max-requests must be positive")
            config["max_requests"] = args.max_requests
        checked = coverage(ROOT, config, read_json(output / "verified_scope.json", {}))
        write_json(output / "coverage.json", {"checked_at": now.isoformat(), **checked})
        if args.coverage_only:
            print(json.dumps({"complete": checked["complete"], "states": checked["states"],
                "races_needing_scope_review": sum(bool(r.get("missing_scope")) for r in checked["races"])}))
            return 0
        if checked["complete"]:
            write_json(state_path, {**state, "complete": True, "checked_at": now.isoformat(), "last_successful_slot": slot})
            if args.disable_task_on_complete:
                if os.name != "nt":
                    raise RuntimeError("Task Scheduler is only supported on Windows")
                subprocess.run(["schtasks.exe", "/Change", "/TN", TASK_NAME, "/Disable"],
                               check=True, timeout=30, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            print("All municipality/race coverage verified")
            return 0
        result = research(config, source_seeds(ROOT, config, set(checked["pending_counties"])), state, now=now)
        failures = sum(x["status"] == "failed" for x in result["attempts"])
        state = {**result, "complete": False, "checked_at": now.isoformat(),
                 "last_attempt_slot": slot if args.scheduled else state.get("last_attempt_slot"),
                 "last_successful_slot": slot if not failures else state.get("last_successful_slot"),
                 "timezone": "America/New_York", "result_rows_modified": 0}
        write_json(state_path, state)
        write_json(output / "review_queue.json", {"checked_at": now.isoformat(), "findings": list(result["findings"].values()),
            "note": "Discovered links, not verified election totals. Validate date, geography, suppression and sums before import."})
        write_change_report(output, now, result, config, checked)
        write_json(output / "runs" / (now.strftime("%Y%m%dT%H%M%SZ") + ".json"),
                   {k: v for k, v in state.items() if k not in {"sources", "findings"}})
        print(json.dumps({"complete": False, "sources_checked": len(result["attempts"]), "failures": failures,
                          "queued_sources": len(result["findings"]), "output": str(output)}))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
