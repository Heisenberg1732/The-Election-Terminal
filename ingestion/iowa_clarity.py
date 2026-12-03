"""Iowa Secretary of State's official precinct results (electionresults.iowa.gov, one Clarity site per county), read and cached. Used by the Iowa municipal builder and importer."""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "iowa_municipal_sources"
BASE = "https://electionresults.iowa.gov/IA"
ELECTIONS = {"GENERAL": "127077", "PRIMARY": "126082"}          # 3 November 2026, 2 June 2026
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"}


def _get(client: httpx.Client, url: str) -> httpx.Response:
    response = client.get(url)
    response.raise_for_status()
    return response


def counties(client: httpx.Client, eid: str) -> list[tuple[str, str]]:
    """(county slug, county event id) for every county taking part."""
    version = _get(client, f"{BASE}/{eid}/current_ver.txt").text.strip()
    settings = _get(client, f"{BASE}/{eid}/{version}/json/en/electionsettings.json").json()
    entries = settings["settings"]["electiondetails"]["participatingcounties"]
    return [(parts[0], parts[1]) for parts in (e.split("|") for e in entries)]


def _county(client: httpx.Client, slug: str, county_eid: str) -> dict:
    base = f"{BASE}/{slug}/{county_eid}"
    if not re.fullmatch(r"[A-Za-z_.'-]+", slug) or not county_eid.isdigit():
        raise ValueError(f"unexpected county entry {slug!r} {county_eid!r}")
    version = _get(client, f"{base}/current_ver.txt").text.strip()
    summary = _get(client, f"{base}/{version}/json/en/summary.json").json()
    details = _get(client, f"{base}/{version}/json/details.json").json()
    return {"county": slug, "eid": county_eid, "ver": version, "url": f"{base}/", "summary": summary, "details": details}


def load(kind: str, *, refresh: bool = False) -> dict[str, dict]:
    """county slug -> {summary, details, url} for one election, from the cache unless `refresh`."""
    eid = ELECTIONS[kind]
    folder = CACHE / eid
    cached = sorted(folder.glob("*.json")) if folder.exists() else []
    if refresh or len(cached) < 99:
        folder.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=90, follow_redirects=True, headers=HEADERS) as client:
            listed = counties(client, eid)
            if len(listed) != 99:
                raise ValueError(f"Iowa election {eid} lists {len(listed)} counties, expected 99")
            with ThreadPoolExecutor(6) as pool:
                for data in pool.map(lambda entry: _county(client, *entry), listed):
                    tmp = folder / f"{data['county']}.tmp"
                    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
                    tmp.replace(folder / f"{data['county']}.json")
        cached = sorted(folder.glob("*.json"))
    return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in cached}


def contests(county: dict) -> list[dict]:
    """Each contest with its title, choices, the county's totals and the per-precinct votes: {title, choices, parties, totals, precincts: [(label, votes)]}."""
    summary = county["summary"]
    summary = summary if isinstance(summary, list) else summary["Contests"]
    details = {c["K"]: c for c in county["details"]["Contests"]}
    out = []
    for contest in summary:
        detail = details.get(contest["K"])
        if detail is None:
            continue
        out.append({"title": contest["C"], "choices": contest["CH"], "parties": contest.get("P") or [], "totals": contest["V"], "precincts": list(zip(detail["P"], detail["V"])),
                    "reported": contest.get("PR"), "of": contest.get("TP")})
    return out
