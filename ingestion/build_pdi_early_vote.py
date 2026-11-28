"""California's free public PDI county mail-return aggregates, once daily.

One public statewide Streamlit page, in a short-lived headless browser; no
account, paid API, AI calls, individual voter records or county-by-county crawl.
Uses exact chart counts, never rounded shares or statewide allocations.
Playwright/Chromium is optional: a missing browser leaves the last good data.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.build_county_early_vote_parties import ProfileError, _date, validate_counts

OUT = Path(__file__).resolve().parent.parent / "app/static/data/early_vote_pdi.json"
URL = "https://tracker.politicaldata.com/?type=statewide"


def parse_charts(charts: list[dict], title: str, *, now: datetime | None = None) -> dict:
    if "2026 General CA Ballot Tracker" not in title or "State of California" not in title:
        raise ProfileError("Not PDI's statewide 2026 general-election tracker")
    maps, dates = [], set()
    for chart in charts:
        for trace in chart.get("data") or []:
            hover = trace.get("hovertemplate") or ""
            if all(key in hover for key in ("total_returned=", "dem_returned=", "rep_returned=")) and trace.get("locations"):
                maps.append(trace)
            for value in trace.get("x") or []:
                if isinstance(value, str) and re.fullmatch(r"2026-\d{2}-\d{2}", value):
                    dates.add(value)
    if len(maps) != 1 or not dates:
        raise ProfileError("PDI county chart/source dates missing or ambiguous")
    day = _date(max(dates), now=now)
    trace = maps[0]
    if len(trace["locations"]) != len(trace.get("customdata", [])):
        raise ProfileError("PDI county labels and counts differ in length")
    counties = {}
    for location, row in zip(trace["locations"], trace["customdata"]):
        match = re.fullmatch(r"CA - (.+) County", location)
        if not match or len(row) < 4 or row[0] != location:
            raise ProfileError("PDI county chart schema changed")
        name = match.group(1)
        if name in counties:
            raise ProfileError("Duplicate PDI county")
        total, dem, rep = row[1:4]
        if any(type(v) is not int or v < 0 for v in (total, dem, rep)):
            raise ProfileError("PDI chart must publish whole counts")
        # All three numbers describe this SAME mail-return group. The remainder
        # is the source's NP+Other category, not a statewide estimate.
        counties[name] = validate_counts({"total": total, "dem": dem, "rep": rep, "ind": total - dem - rep, "unknown": 0})
    if not 50 <= len(counties) <= 58:
        raise ProfileError("Unexpected California county coverage; keeping last good data")
    return {"asOfDate": day, "basis": "registration", "basisLabel": "Party registration of returned mail ballots",
            "scope": "mail_returns", "source": {"name": "PDI public California ballot tracker", "url": URL},
            "note": "Returned mail ballots only, not the entire early electorate or candidate votes. "
                    "Tracker period end date; counties update on different schedules. Counties absent from PDI's map remain unallocated.",
            "counties": counties}


def collect() -> tuple[list[dict], str]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(URL, wait_until="domcontentloaded", timeout=35000)
            page.wait_for_function("""() => [...document.querySelectorAll('.js-plotly-plot')].some(
                e => (e.data || []).some(t => (t.hovertemplate || '').includes('dem_returned=')))""", timeout=40000)
            charts = page.locator(".js-plotly-plot").evaluate_all("""els => els.map(e => ({data: (e.data || []).map(t => ({
                locations: t.locations, customdata: t.locations ? t.customdata : undefined,
                hovertemplate: t.hovertemplate, x: t.x}))}))""")
            return charts, page.locator("body").inner_text()
        finally:
            browser.close()


def main(only=None, *, out: Path = OUT, loader=collect, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"states": {}}
    if only is not None and "CA" not in only:
        return data
    states = data.setdefault("states", {})
    report = {"failed": [], "updated": [], "errors": {}}
    try:
        charts, title = loader()
        entry = parse_charts(charts, title, now=now)
        old = states.get("CA", {})
        if old and entry["asOfDate"] < old["asOfDate"]:
            raise ProfileError("PDI date regressed; keeping last good profile")
        states["CA"] = {**entry, "checkedAt": now.isoformat(), "status": "ok"}
        report["updated"].append("CA")
    except Exception as exc:
        # Includes optional browser missing/startup/navigation/DOM errors. A
        # failed scrape never clears the last good file or affects app startup.
        report["failed"].append("CA")
        report["errors"]["CA"] = f"{type(exc).__name__}: {exc}"[:250]
        if states.get("CA"):
            states["CA"] = {**states["CA"], "checkedAt": now.isoformat(), "status": "kept_unavailable"}
    data.update(builtAt=now.isoformat(), report=report)
    atomic_write_json(out, data)
    return data


if __name__ == "__main__":
    print(json.dumps(main()["report"]))
