"""Builds app/static/data/leg_<key>_polls.json (one per page in legislature_polling_client.PAGES) from real, sourced Wikipedia polling (see
app/services/legislature_polling_client.py): every poll plus an unweighted mean per party over the polls of the last AVERAGE_WINDOW_DAYS before the newest
one. Each poll column is matched to a party of leg_<key>_parties.json by its Wikipedia article title (never by name guessing); a column with no match keeps
its header abbreviation and a neutral colour. A party a poll does not list is "not polled", never zero. Vote intention only -- no seat projections.

Usage: python -m ingestion.build_legislature_polls [key ...]
"""
from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

from app.services import legislature_polling_client as client
from ingestion.atomic_write import atomic_write_json

DATA = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
AVERAGE_WINDOW_DAYS = 30
NEUTRAL = "#8a8f98"


def party_index(key: str) -> dict[str, dict]:
    path = DATA / f"leg_{key}_parties.json"
    if not path.exists():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8"))["parties"]
    index = {p["article"]: p for p in rows if p.get("article")}
    by_name = {p["name"]: p for p in rows}
    for article, name in client.LAYOUTS.get(key, {}).get("names", {}).items():     # columns that link a differently titled article
        if name in by_name:
            index[article] = by_name[name]
    return index


def build(key: str, polls: list[client.LegislaturePoll], targets: dict[str, str]) -> dict:
    index = party_index(key)

    def name_of(article: str) -> str:
        p = index.get(article)
        return (p.get("abbr") or p["name"]) if p else targets.get(article, article)

    dated = sorted((p for p in polls if p.field_date), key=lambda p: p.field_date, reverse=True)
    newest = dated[0].field_date if dated else None
    window = [p for p in dated if p.field_date >= newest - timedelta(days=AVERAGE_WINDOW_DAYS)] if newest else []
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in window:
        for article, pct in poll.party_pct.items():
            sums[article] = sums.get(article, 0.0) + pct
            counts[article] = counts.get(article, 0) + 1
    averaged = sorted(({
        "party": name_of(a), "fullName": (index.get(a) or {}).get("name", name_of(a)), "avgPct": round(sums[a] / counts[a], 2), "pollCount": counts[a],
        "color": (index.get(a) or {}).get("color") or client.LAYOUTS.get(key, {}).get("colors", {}).get(a, NEUTRAL), "leader": (index.get(a) or {}).get("leader"), "photo": (index.get(a) or {}).get("photo"),
    } for a in sums), key=lambda r: -r["avgPct"])
    return {"averaged": averaged, "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(window)},
            "polls": [{"pollster": p.pollster, "fieldDate": p.field_date.isoformat(), "sampleSize": p.sample_size,
                       "partyPct": {name_of(a): v for a, v in p.party_pct.items()}, "sourceUrl": p.source_url} for p in dated]}


def main(keys: list[str] | None = None) -> None:
    for key in keys or list(client.PAGES):
        text = client.fetch_wikitext(client.PAGES[key])
        polls = client.polls_of(key, text) if text else []
        if not polls:
            print(f"{key}: no polls parsed; keeping the existing file")
            continue
        data = build(key, polls, client.party_targets(text, key))
        atomic_write_json(DATA / f"leg_{key}_polls.json", data)
        print(f"{key}: {len(data['polls'])} polls, {len(data['averaged'])} parties")


if __name__ == "__main__":
    main(sys.argv[1:] or None)
