"""Builds app/static/data/elsalvador_polls.json from real, sourced Wikipedia polling for El Salvador's 28 February
2027 elections (see app/services/elsalvador_polling_client.py for the source and table handling).

Two sets, one per election: "president" (party preference for the presidency) and "legislative" (nationwide
legislative vote intention). Each has every poll plus an unweighted mean per party over the polls of the last
AVERAGE_WINDOW_DAYS before that set's newest poll; a party a poll does not list is "not polled", never zero. Party
metadata (name, colour, leader, photo) comes from elsalvador_parties.json (ingestion/build_elsalvador_parties.py).
Percentages are as the pollsters report them: undecided / "none" answers are not redistributed.

Usage: python -m ingestion.build_elsalvador_polls
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from app.services import elsalvador_polling_client as client
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path("app/static/data")
AVERAGE_WINDOW_DAYS = 30
NEUTRAL = "#8a8f98"
KEYS = {"PRESIDENT": "president", "LEGISLATIVE": "legislative"}


def parties_by_abbr() -> dict[str, dict]:
    path = STATIC_DATA_DIR / "elsalvador_parties.json"
    if not path.exists():
        return {}
    return {p["abbr"]: p for p in json.loads(path.read_text(encoding="utf-8"))["parties"]}


def _poll_json(poll: client.SalvadoranPoll) -> dict:
    return {
        "pollster": poll.pollster,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "sampleSize": poll.sample_size,
        "partyPct": poll.party_pct,
        "sourceUrl": poll.source_url,
    }


def build_set(polls: list[client.SalvadoranPoll], meta: dict[str, dict]) -> dict:
    dated = sorted((p for p in polls if p.field_date), key=lambda p: p.field_date, reverse=True)
    newest = dated[0].field_date if dated else None
    window = [p for p in dated if p.field_date >= newest - timedelta(days=AVERAGE_WINDOW_DAYS)] if newest else []
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in window:
        for abbr, pct in poll.party_pct.items():
            sums[abbr] = sums.get(abbr, 0.0) + pct
            counts[abbr] = counts.get(abbr, 0) + 1
    averaged = sorted(
        ({
            "party": abbr, "fullName": (meta.get(abbr) or {}).get("name", abbr),
            "avgPct": round(sums[abbr] / counts[abbr], 2), "pollCount": counts[abbr],
            "color": (meta.get(abbr) or {}).get("color", NEUTRAL), "leader": (meta.get(abbr) or {}).get("leader"),
            "photo": (meta.get(abbr) or {}).get("photo"),
        } for abbr in sums),
        key=lambda a: -a["avgPct"],
    )
    return {"averaged": averaged, "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(window)},
            "polls": [_poll_json(p) for p in dated]}


def build(by_office: dict[str, list[client.SalvadoranPoll]]) -> dict:
    meta = parties_by_abbr()
    return {KEYS[k]: build_set(v, meta) for k, v in by_office.items()}


def main() -> None:
    data = build(client.fetch_and_parse())
    if not all(data[k]["polls"] for k in data):
        raise RuntimeError("no Salvadoran polls parsed for an election; keeping the existing elsalvador_polls.json")
    atomic_write_json(STATIC_DATA_DIR / "elsalvador_polls.json", data)
    print("Wrote elsalvador_polls.json (" + ", ".join(f"{k}: {len(v['polls'])} polls" for k, v in data.items()) + ")")


if __name__ == "__main__":
    main()
