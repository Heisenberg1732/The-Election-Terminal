"""The 2026 German states' party-list figures from the official results tables (germany_2026_statewide_votes.json): each listed party's votes and share, and
`valid_votes`, the total of every party -- so the page can show the rest as "Others" and the list adds to 100 (app/services/vote_shares.py)."""
from __future__ import annotations

import json
from pathlib import Path

from app.services import vote_shares

FIGURES = json.loads(Path(__file__).with_name("germany_2026_statewide_votes.json").read_text(encoding="utf-8"))["states"]
DATA = Path(__file__).resolve().parents[1] / "app/static/data"


def apply(summary: dict, state: str) -> dict:
    """`state`: the constituency file's name without "germany_" and "_constituencies" ("berlin"). A state with no figures (not yet voted) is left as it is."""
    figures = FIGURES.get(state)
    if not figures or summary.get("status") == "COUNTING":
        return summary
    summary["valid_votes"] = figures["valid_votes"]
    for party in summary.get("parties", []):
        votes = figures["parties"].get(party["party_abbrev"])
        if votes is not None:
            party["votes"], party["pct"] = votes, round(votes / figures["valid_votes"], 4)
    return summary


OTHERS = {"party": "Others", "party_abbrev": "Others", "color": "#8a8f98", "won": False, "other": True}
TYPO = 0.0015          # a printed share is this close to its row's votes unless one of the two is mistyped


def _misses(printed: list[dict], total: int) -> tuple[int, float]:
    """How badly the printed shares fit a total: rows that do not fit it, then by how much in all."""
    errors = [abs(row["pct"] - row["votes"] / total) for row in printed]
    return sum(error > TYPO for error in errors), sum(errors)


def settle(rows: list[dict], total: int | None = None, *, candidates: bool = False) -> list[dict]:
    """One constituency's list, with shares worked out from its votes so they add to exactly 100 (the sources print them rounded to one decimal, or leave them
    blank). `total`: the source's own total of valid votes, where it prints one. It says that a row is missing (an "Others" row carries the rest), or, where one
    row's printed share fits the total only with that difference added to the row, that the row's votes are mistyped. Rows without votes are left alone."""
    rows = [row for row in rows if not row.get("other")]
    if not rows or any(row.get("votes") is None for row in rows) or not sum(row["votes"] for row in rows):
        return rows
    listed = sum(row["votes"] for row in rows)
    printed = [row for row in rows if row.get("pct") is not None]
    others = None
    if total and total != listed and printed:
        off = [row for row in printed if abs(row["pct"] - row["votes"] / total) > TYPO]
        if len(off) == 1 and abs(off[0]["pct"] - (off[0]["votes"] + total - listed) / total) <= TYPO < abs(off[0]["pct"] - off[0]["votes"] / listed):
            off[0]["votes"] += total - listed
        elif total > listed and _misses(printed, total) < _misses(printed, listed):
            others = {**OTHERS, "votes": total - listed, **({"candidate": "Other candidates"} if candidates else {})}
    rows = sorted(rows, key=lambda row: -row["votes"]) + ([others] if others else [])
    stated = vote_shares.shares({index: row["votes"] for index, row in enumerate(rows)})
    for index, row in enumerate(rows):
        row["pct"] = round(stated[index] / 100, 4)
    return rows


def apply_to_files(write: bool) -> list[str]:
    """The same for the files already on disk; returns the states that change."""
    from ingestion.atomic_write import atomic_write_json

    changed = []
    for state in FIGURES:
        path = DATA / f"germany_{state}_constituencies.geojson"
        data = json.loads(path.read_text(encoding="utf-8"))
        summary = data.get("properties", {}).get("statewide_results")
        if not summary:
            continue
        before = json.dumps(summary, sort_keys=True)
        apply(summary, state)
        if json.dumps(summary, sort_keys=True) != before:
            changed.append(state)
            if write:
                atomic_write_json(path, data)
    return changed
