"""Builds app/static/data/com_<key>_polls.json (see app/services/upcoming_president_polling_client.py): every poll plus an unweighted mean per candidate over
the polls of the last AVERAGE_WINDOW_DAYS before the newest one. A candidate a poll does not list is "not polled", never zero. A portrait is used only where
the app already holds an approved one for that name. A source that yields nothing leaves the existing file alone.

Usage: python -m ingestion.build_upcoming_president_polls [key ...]
"""
from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

from app.services import upcoming_president_polling_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion.portrait_manifest import canonical_for

DATA = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
AVERAGE_WINDOW_DAYS = 60
PALETTE = ("#2b6cb0", "#c0392b", "#2f855a", "#b7791f", "#6b46c1", "#0f766e", "#97266d", "#4a5568", "#c05621", "#2c5282")


def held_photos(key: str) -> dict[str, str]:
    """{name: portrait} from the election's own candidate file."""
    path = DATA / f"com_{key}_president_candidates.json"
    rows = json.loads(path.read_text(encoding="utf-8")).get("candidates", []) if path.exists() else []
    return {row["name"]: row["photo"] for row in rows if row.get("photo")}


def build(polls: list, colors: dict[str, str], photos: dict[str, str] | None = None) -> dict:
    photos = photos or {}
    dated = sorted(polls, key=lambda p: p.field_date, reverse=True)
    window = [p for p in dated if p.field_date >= dated[0].field_date - timedelta(days=AVERAGE_WINDOW_DAYS)]
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in window:
        for name, pct in poll.party_pct.items():
            sums[name] = sums.get(name, 0.0) + pct
            counts[name] = counts.get(name, 0) + 1
    names = list(sums)
    averaged = sorted(({
        "party": name, "fullName": name, "avgPct": round(sums[name] / counts[name], 2), "pollCount": counts[name],
        "color": colors.get(name) or PALETTE[names.index(name) % len(PALETTE)], "leader": name, "photo": canonical_for(name) or photos.get(name),
    } for name in names), key=lambda r: -r["avgPct"])
    return {"averaged": averaged, "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(window)},
            "polls": [{"pollster": p.pollster, "fieldDate": p.field_date.isoformat(), "sampleSize": p.sample_size, "partyPct": p.party_pct,
                       "sourceUrl": p.source_url} for p in dated]}


def main(keys: list[str] | None = None) -> None:
    for key in keys or list(client.PAGES):
        polls, colors = client.fetch_and_parse(key)
        if not polls:
            print(f"{key}: no polls parsed; keeping the existing file")
            continue
        data = build(polls, colors, held_photos(key))
        atomic_write_json(DATA / f"com_{key}_polls.json", data)
        print(f"{key}: {len(data['polls'])} polls, {len(data['averaged'])} candidates")


if __name__ == "__main__":
    main(sys.argv[1:] or None)
