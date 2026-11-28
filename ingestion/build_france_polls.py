"""Builds app/static/data/france_polls.json from real, sourced Wikipedia polling for France's 2027
presidential election (see app/services/france_polling_client.py for the source and table handling).

First-round polling only (every declared candidate's unweighted average plus every individual poll). The
head-to-head runoff polls on the source page are hypothetical matchups and are deliberately not collected. The average is a plain mean
over the polls of the last AVERAGE_WINDOW_DAYS before the newest poll, not this app's US recency/house-effect
weighting. A poll is tested in several SCENARIOS (candidate fields); within one poll a candidate's value is
the mean of the scenarios that include them, then each poll counts once. A candidate absent from a scenario
("?" in the source) is "not tested", never zero. Individual scenarios are kept as separate rows. Only declared candidates get an average (people polled
but not running, e.g. figures who have declined, appear in the poll rows only).

Usage: python -m ingestion.build_france_polls
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.services import france_polling_client as client
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path("app/static/data")
AVERAGE_WINDOW_DAYS = 30


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")


def _poll_json(poll: client.FrancePoll) -> dict:
    label = poll.pollster if poll.scenarios == 1 else f"{poll.pollster} (scenario {poll.scenario})"
    return {
        "pollster": label,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "sampleSize": poll.sample_size,
        "candidatePct": poll.candidate_pct,
        "sourceUrl": poll.source_url,
    }


def declared_names() -> set[str] | None:
    """Names of the declared candidates (ingestion/build_france_candidates.py), or None if not built yet."""
    path = STATIC_DATA_DIR / "france_candidates.json"
    if not path.exists():
        return None
    return {c["name"] for c in json.loads(path.read_text(encoding="utf-8"))["candidates"]}


def block(polls: list[client.FrancePoll], only: set[str] | None = None) -> dict:
    dated = sorted((p for p in polls if p.field_date), key=lambda p: p.field_date, reverse=True)
    newest = dated[0].field_date if dated else None
    window = [p for p in dated if p.field_date >= newest - timedelta(days=AVERAGE_WINDOW_DAYS)] if newest else []
    # one value per candidate per poll: the mean of that poll's scenarios that test them
    per_poll: dict[tuple, dict[str, list[float]]] = {}
    for p in window:
        entry = per_poll.setdefault((p.pollster, p.field_date), {})
        for name, pct in p.candidate_pct.items():
            entry.setdefault(name, []).append(pct)
    sums: dict[str, list[float]] = {}
    for entry in per_poll.values():
        for name, vals in entry.items():
            sums.setdefault(name, []).append(sum(vals) / len(vals))
    averaged = sorted(
        ({"candidate": n, "avgPct": round(sum(v) / len(v), 2), "pollCount": len(v)}
         for n, v in sums.items() if only is None or n in only),  # averages only for declared candidates
        key=lambda a: -a["avgPct"],
    )
    return {
        "averaged": averaged,
        "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(per_poll)},
        "polls": [_poll_json(p) for p in dated],
    }


def build(first: list[client.FrancePoll]) -> dict:
    declared = declared_names()
    out = {"firstRound": block(first, declared), "meta": {
        "sourceUrl": client.SOURCE_URL, "electionDates": client.ELECTION_DATES,
        "builtAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}}
    return out


def main() -> None:
    first = client.fetch_and_parse()
    data = build(first)
    if not data["firstRound"]["polls"]:
        raise RuntimeError("no French polls parsed; keeping the existing france_polls.json")
    atomic_write_json(STATIC_DATA_DIR / "france_polls.json", data)
    print(f"Wrote france_polls.json ({len(data['firstRound']['polls'])} first-round scenario rows, "
          "no runoff matchups)")


if __name__ == "__main__":
    main()
