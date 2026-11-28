"""Which counties of NJ, PA, IL, NY and MI publish their results on Clarity Elections, and which 2026 elections each has.

Clarity (results.enr.clarityelections.com) serves a directory per county, /{ST}/{County}/elections.json, and per-precinct detail for each election; a county not on it answers 404. The county
name is part of the URL, so each county is tried under a few spellings (DuPage, St. Clair -> StClair / SaintClair, De Witt -> DeWitt ...). Read-only: it only asks which elections exist.

    python -m ingestion.inventory_clarity_counties            # writes data/municipal_sources_inventory.json and prints a summary
"""
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "municipal_sources_inventory.json"
STATES = {"34": "NJ", "42": "PA", "17": "IL", "36": "NY", "26": "MI"}        # Arkansas is out of scope: its townships are not reporting units
BASE = "https://results.enr.clarityelections.com"
HEADERS = {"User-Agent": "TheElectionTerminal/1.0 (public election map; county source inventory)"}


def slugs(name: str) -> list[str]:
    base = re.sub(r"\s+(County|Parish)$", "", name).strip()
    plain = re.sub(r"[ .'\-]", "", base)
    variants = [plain, re.sub(r"^St", "Saint", plain), re.sub(r"^Saint", "St", plain), base.replace(" ", "_"), base.replace(" ", "%20")]
    seen, out = set(), []
    for v in variants:
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out[:4]


async def probe(client: httpx.AsyncClient, gate: asyncio.Semaphore, abbr: str, fips: str, name: str) -> dict:
    result = {"state": abbr, "county_fips": fips, "county": name, "platform": None, "slug": None, "elections": []}
    for slug in slugs(name):
        async with gate:
            try:
                response = await client.get(f"{BASE}/{abbr}/{slug}/elections.json")
            except httpx.HTTPError:
                continue
        if response.status_code != 200:
            continue
        try:
            rows = response.json()
        except ValueError:
            continue
        result.update(platform="clarity", slug=slug, elections=[{"eid": r.get("EID"), "name": r.get("ElectionName"), "date": r.get("Date")} for r in rows if "2026" in str(r.get("ElectionName", "")) or "2026" in str(r.get("Date", ""))])
        return result
    return result


async def main() -> int:
    db = sqlite3.connect(f"file:{ROOT / 'data' / 'election.db'}?mode=ro", uri=True)
    counties = [(fips, abbr, name) for state, abbr in STATES.items() for fips, name in db.execute("select fips, name from counties where state_fips=? order by name", (state,))]
    db.close()
    gate = asyncio.Semaphore(8)
    async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers=HEADERS) as client:
        results = await asyncio.gather(*(probe(client, gate, abbr, fips, name) for fips, abbr, name in counties))
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    for abbr in STATES.values():
        mine = [r for r in results if r["state"] == abbr]
        on = [r for r in mine if r["platform"]]
        with_2026 = [r for r in on if r["elections"]]
        print(f"{abbr}: {len(mine)} counties | on Clarity {len(on)} | with a 2026 election listed {len(with_2026)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
