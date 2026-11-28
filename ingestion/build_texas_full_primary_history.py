"""Reviewed public county aggregates including primary Election Day history.

Only these five county pages document full March 2026 primary rosters. Other
pages on the same site use incomplete history or precinct lean estimates and
are deliberately not imported. No individual voter records or modeled counts.
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from ingestion.atomic_write import atomic_write_json
from ingestion.build_county_early_vote_parties import ProfileError, _date, download, validate_counts

OUT = Path(__file__).resolve().parent.parent / "app/static/data/early_vote_texas_history.json"
COUNTIES = {"Harris": "harris", "Dallas": "dallas", "Travis": "travis", "Tarrant": "tarrant", "Hidalgo": "hidalgo"}
BASE = "https://votes.stevenrdavid.com"


def parse_county(html: str, county: str, *, now: datetime | None = None) -> dict:
    if county not in COUNTIES:
        raise ProfileError("County's full primary-history methodology has not been reviewed")
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    title = soup.title.get_text() if soup.title else ""
    if f"{county} County" not in title or "2026" not in title or "Nov 3 general" not in text:
        raise ProfileError("Wrong county or election page")
    match = re.search(r"Data through (Oct(?:ober)? \d{1,2}, 2026)", text)
    if not match:
        raise ProfileError("Missing county source date")
    day = _date(datetime.strptime(match[1].replace("October", "Oct"), "%b %d, %Y").date().isoformat(), now=now)
    # Never evaluate downloaded JavaScript. Decode only its aggregate JSON.
    raw = None
    for script in soup.find_all("script"):
        content = script.get_text()
        marker = re.search(r"\bconst RAW\s*=\s*", content)
        if marker:
            if raw is not None:
                raise ProfileError("Ambiguous county aggregate")
            raw, _ = json.JSONDecoder().raw_decode(content[marker.end():])
    tables = [value for key, value in (raw or {}).items() if key.endswith("_party")]
    if len(tables) != 1:
        raise ProfileError("Missing/ambiguous party aggregate table")
    rows = [row for row in csv.DictReader(io.StringIO(tables[0])) if row.get("zip") == "All" and row.get("general") == "Nov 2026"]
    if len(rows) != 2 or sum(row.get("kind") == "Early vote" for row in rows) != 1 or sum(row.get("kind", "").startswith("Mail") for row in rows) != 1:
        raise ProfileError("Expected exactly one current countywide early and mail row")
    counts = dict.fromkeys(("total", "dem", "rep", "ind", "unknown"), 0)
    for row in rows:
        values = {}
        for dest, key in (("total", "total"), ("dem", "dem"), ("rep", "rep"), ("unknown", "none")):
            if not re.fullmatch(r"\d+", row.get(key, "")):
                raise ProfileError("Expected whole observed counts")
            values[dest] = int(row[key])
        parsed = validate_counts({**values, "ind": 0})
        for key in counts:
            counts[key] += parsed[key]
    url = f"{BASE}/{COUNTIES[county]}/"
    return {**counts, "asOfDate": day, "historyCoverage": "full_primary_2026", "scope": "early_rosters",
            "source": {"name": f"Steven David / {county} County official roster aggregates", "url": url},
            "note": "Observed March 2026 primary participation including early, mail and Election Day history. "
                    "Counts cover general-election early voters in the source's matched records; not candidate votes. "
                    "People without identifiable primary participation remain unknown."}


def main(only=None, *, out: Path = OUT, get=requests.get, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"states": {}}
    entry = data.setdefault("states", {}).setdefault("TX", {"basis": "primary_history", "counties": {}})
    report = {"failed": [], "updated": [], "errors": {}}
    for county, slug in COUNTIES.items():
        if only is not None and county not in only:
            continue
        old = entry["counties"].get(county, {})
        try:
            body, tokens = download(f"{BASE}/{slug}/", old, get=get)
            row = parse_county(body.decode("utf-8"), county, now=now) if body is not None else dict(old)
            if old and row["asOfDate"] < old["asOfDate"]:
                raise ProfileError("County source date regressed")
            entry["counties"][county] = {**row, **tokens, "checkedAt": now.isoformat(), "status": "ok"}
            if body is not None:
                report["updated"].append(county)
        except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
            report["failed"].append(county)
            report["errors"][county] = str(exc)[:220]
            if old:
                entry["counties"][county] = {**old, "checkedAt": now.isoformat(), "status": "kept_unavailable"}
    entry["asOfDate"] = max((row["asOfDate"] for row in entry["counties"].values()), default=None)
    data.update(builtAt=now.isoformat(), report=report)
    atomic_write_json(out, data)
    return data


if __name__ == "__main__":
    print(json.dumps(main()["report"]))
