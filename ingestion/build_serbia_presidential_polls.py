"""Builds app/static/data/serbia_presidential_polls.json for Serbia's presidential
election of 27 December 2026 (see app/services/serbia_presidential_polling_client.py
for the sources). Same shape as serbia_polls.json: every poll, plus an unweighted
mean per candidate over the polls in the last AVERAGE_WINDOW_DAYS before the
newest one. A candidate a survey gave no figure for is left out of that survey,
never counted as zero. A survey marked `in_average: False` (it asked about a
race that is not the one on the ballot) is listed but left out of the mean.

Usage:
  python -m ingestion.build_serbia_presidential_polls
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from app.services import serbia_presidential_polling_client as client
from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json
from ingestion.serbia_presidential_candidates import BALLOT_ORDER, CANDIDATES

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
AVERAGE_WINDOW_DAYS = 60
_BY_NAME = {c["name"]: c for c in CANDIDATES}
_ON_BALLOT = [c["name"] for c in CANDIDATES if c["id"] in BALLOT_ORDER]


def build_from_polls(polls: list[client.PresidentialPoll]) -> dict:
    polls = sorted(polls, key=lambda p: p.field_date, reverse=True)
    newest = polls[0].field_date if polls else None
    window = [p for p in polls if p.field_date >= newest - timedelta(days=AVERAGE_WINDOW_DAYS)] if polls else []
    counted = [p for p in window if p.in_average]
    shares: dict[str, list[float]] = {}
    for poll in counted:
        for name, pct in poll.candidate_pct.items():
            shares.setdefault(name, []).append(pct)
    averaged = [
        {"party": name, "fullName": name, "avgPct": round(sum(values) / len(values), 2), "pollCount": len(values), "color": _BY_NAME[name]["color"],
         "photo": portrait_manifest.canonical_for(name) or _BY_NAME[name]["photo"]}
        for name, values in shares.items()
    ]
    averaged.sort(key=lambda a: -a["avgPct"])
    return {
        "averaged": averaged,
        "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(counted)},
        "note": " ".join(p.note for p in window if p.note) or None,
        "polls": [
            {"pollster": p.pollster, "fieldDate": p.field_date.isoformat(), "fieldDateRaw": p.field_date_raw, "sampleSize": p.sample_size,
             "partyPct": p.candidate_pct, "sourceUrl": p.source_url,
             "partialRelease": any(name not in p.candidate_pct for name in _ON_BALLOT), "notAveraged": not p.in_average}
            for p in polls
        ],
    }


def main() -> None:
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    data = build_from_polls(client.fetch_and_parse())
    atomic_write_json(STATIC_DATA_DIR / "serbia_presidential_polls.json", data)
    print(f"Wrote serbia_presidential_polls.json ({len(data['polls'])} polls, {len(data['averaged'])} candidates)")


if __name__ == "__main__":
    main()
