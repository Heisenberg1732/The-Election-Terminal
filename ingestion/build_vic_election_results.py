"""Builds app/static/data/australia_vic_election_results.json for the Victorian
Legislative Assembly election of Saturday November 28, 2026, from the Victorian
Electoral Commission (see app/services/vec_client.py).

The 2026 election has not happened, so the file holds its schedule (the VEC's
timeline; voting 8 am to 6 pm Melbourne time) with no results, plus each
district's result at the previous (2022) state election as a baseline. Narracan's
baseline is its supplementary election result. No result is written for 2026
until a source exists; the map shows "election not held yet".

Stops rather than publish if there are not 88 districts or a page does not parse.
Usage: python -m ingestion.build_vic_election_results
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from app.services import vec_client as vec
from ingestion import australia_parties as parties
from ingestion.atomic_write import atomic_write_json

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "australia_vic_election_results.json"
TIMELINE = [
    ("2026-11-03", "Issue of writs (6 pm); electoral roll closes (8 pm)"),
    ("2026-11-04", "Nominations open; postal vote applications open"),
    ("2026-11-09", "Nominations close (12 noon)"),
    ("2026-11-18", "Early voting opens"),
    ("2026-11-27", "Early voting closes (6 pm)"),
    ("2026-11-28", "Election day: voting 8 am to 6 pm"),
]  # as printed on https://www.vec.vic.gov.au/voting/2026-state-election


def build() -> dict:
    names = vec.parse_district_list(vec.fetch(vec.DISTRICTS_PAGE))
    if len(names) != 88:
        raise SystemExit(f"expected 88 districts, found {len(names)}")
    previous, party_info = {}, {}
    for name in names:
        url = vec.NARRACAN_SUPPLEMENTARY if name == "Narracan" else vec.RESULT_PAGE.format(slug=vec.slug(name))
        page = vec.parse_district_page(vec.fetch(url))
        cands = page["candidates"]
        for c in cands + page["final"]:
            pid, col = parties.vic_party(c["party"])
            c["partyId"] = pid
            party_info.setdefault(pid, {"name": c["party"] if pid != "ALP" else "Australian Labor Party", "color": col})
        cands.sort(key=lambda c: -c["votes"])
        final = sorted(page["final"], key=lambda c: -c["votes"])
        winner = final[0] if final else cands[0]
        if not final and (winner["pct"] or 0) <= 50:
            raise SystemExit(f"{name}: no final count and no first-preference majority")
        previous[vec.slug(name)] = {
            "name": name, "formal": sum(c["votes"] for c in cands), "candidates": cands, "finalCount": final,
            "winner": {"name": winner["name"], "partyId": winner["partyId"], "party": winner["party"]},
            "decidedOn": "preferences" if final else "first preferences",
            "election": "2022 supplementary election" if name == "Narracan" else "2022 state election",
            "source": url,
        }
    seats = Counter(d["winner"]["partyId"] for d in previous.values())
    first: Counter = Counter()
    for d in previous.values():
        for c in d["candidates"]:
            first[c["partyId"]] += c["votes"]
    total = sum(first.values())
    return {
        "election": {
            "jurisdiction": "VIC", "name": "2026 Victorian state election", "chamber": "Legislative Assembly",
            "date": "2026-11-28", "status": "SCHEDULED", "final": False, "seats": 88, "majoritySeats": 45,
            "timezone": "Australia/Melbourne", "votingHours": "8:00 AM – 6:00 PM",
            "pollOpen": "08:00", "pollClose": "18:00",
            "timeline": [{"date": d, "event": e} for d, e in TIMELINE],
            "source": "https://www.vec.vic.gov.au/voting/2026-state-election", "sourceName": "Victorian Electoral Commission",
            "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        "districtList": [{"id": vec.slug(n), "name": n} for n in names],
        "parties": party_info,
        "districts": {},
        "previous": {
            "label": "2022 state election",
            "seats": dict(seats.most_common()),
            "firstPrefs": [{"partyId": p, "votes": v, "pct": round(v / total * 100, 2)} for p, v in first.most_common()],
            "formal": total,
            "districts": previous,
        },
    }


if __name__ == "__main__":
    if OUT.exists():
        import json
        existing = json.loads(OUT.read_text(encoding='utf-8'))
        if existing.get('districts') or existing.get('election', {}).get('status') in {'COUNTING', 'FINAL'}:
            raise SystemExit('Refusing to overwrite current Victoria results with an empty election shell')
    data = build()
    atomic_write_json(OUT, data)
    print("wrote", OUT.name, data["previous"]["seats"])
