"""Builds app/static/data/serbia_presidential_results.json for Serbia's early
presidential election, held in a single round on December 25, 2026.

Status as of this build (2026-10-14): President Aleksandar Vučić resigned on
September 27, 2026, and English Wikipedia's "2026 Serbian presidential
election" gives December 25, 2026 as the date (lead and infobox; its "Election
date" section still describes a window of November 1 to December 26, and the
Global Election Index record lists December 27 as tentative, so the date was
not confirmed against an official call). RIK's results service lists no
presidential election yet, and no candidate has been proclaimed: nominations
close 20 days before polling day and need 10,000 signatures. Until the election
appears in RIK's service, this file holds the date and no candidates or numbers.

Once RIK adds a presidential event to its results service (see
app/services/serbia_rik_client.py), this reads it the same way the parliamentary
count is read: national totals plus every municipality. A candidate is one row
of RIK's table; RIK gives no party colours or photos, so candidates get a plain
categorical colour by ballot number, and the candidate's name is RIK's own,
transliterated to Latin. The event's type id and the wording of its rows could
not be seen before it exists, so discovery looks at every election type other
than the parliamentary, local and provincial ones for an event named
"Председнички" and takes the first one.

Usage:
  python -m ingestion.build_serbia_presidential_results
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.services import serbia_rik_client as rik
from ingestion.atomic_write import atomic_write_json
from ingestion.build_serbia_election_results import Agg, national_json, rik_shape_key, with_call_characterization
from ingestion.serbia_names import to_latin

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC / "serbia_presidential_results.json"
RESULTS_2026_PATH = STATIC / "serbia_election_results.json"

ELECTION_DATE = "2026-12-25"
SOURCES = [
    "https://en.wikipedia.org/wiki/2026_Serbian_presidential_election",
    "https://electionindex.org/election/serbia-presidential-2026",
]

PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf", "#bcbd22", "#7f7f7f"]


def candidate_name(raw: str) -> str:
    """RIK's row text for a candidate -> a readable Latin name."""
    text = re.sub(r"^\s*\d+\.\s*", "", raw or "")
    text = re.sub(r"^(ПРЕДСЕДНИЧКИ\s+)?(КАНДИДАТ|ИЗБОРНА ЛИСТА)\s*", "", text, flags=re.I).strip()
    return to_latin(text).title()


def lists_from(results: rik.Results) -> list[dict]:
    return [
        {
            "number": row.number,
            "short": candidate_name(row.name),
            "name": candidate_name(row.name),
            "leader": None,
            "photo": None,
            "color": PALETTE[(row.number - 1) % len(PALETTE)],
            "minority": False,
        }
        for row in results.lists
    ]


def build_round(client: rik.RikClient, round_id: int, election_type: int, name: str) -> dict:
    nat = client.results(round_id, election_type=election_type)
    out = {"roundId": round_id, "type": election_type, "name": name, "lists": [], "national": None, "municipalities": {}, "other": {}}
    if not nat.has_data:
        return out
    by_shape: dict[str, Agg] = {}
    other: dict[str, Agg] = {}
    for unit in client.units(round_id, election_type):
        result = client.results(round_id, unit.region, unit.id, election_type)
        key = rik_shape_key(unit)
        target = by_shape if key else other
        label = key or {rik.REGION_PENAL: "penal", rik.REGION_ABROAD: "abroad"}.get(unit.region, f"region{unit.region}")
        target.setdefault(label, Agg()).add(result)
    out.update(
        lists=lists_from(nat),
        municipalities={k: a.to_json() for k, a in sorted(by_shape.items())},
        other={k: a.to_json() for k, a in other.items()},
    )
    previous = None
    if OUT_PATH.exists():
        previous = ((json.loads(OUT_PATH.read_text(encoding="utf-8")).get("round") or {}).get("national"))
    out["national"] = with_call_characterization(
        national_json(nat), f"serbia_presidential_{round_id}", municipalities=out["municipalities"], other=out["other"], previous=previous, target="majority",
    )
    return out


def build(client: rik.RikClient) -> dict:
    found = client.presidential_rounds()
    round_data = None
    if found:
        round_id, (election_type, name) = sorted(found.items())[0]
        round_data = build_round(client, round_id, election_type, name)
    status = "SCHEDULED" if not round_data or not round_data["national"] else "COUNTING"
    return {
        "status": status,
        "electionDate": ELECTION_DATE,
        "sources": SOURCES,
        "round": round_data,
    }


def main() -> bool:
    """Write the file. Returns True while a presidential count is in progress
    (the updater then polls quickly)."""
    data = build(rik.RikClient())
    atomic_write_json(OUT_PATH, data)
    print(f"Wrote serbia_presidential_results.json (status {data['status']})")
    nat = (data["round"] or {}).get("national")
    return bool(nat and nat["stationsProcessed"] < nat["stationsTotal"])


if __name__ == "__main__":
    main()
