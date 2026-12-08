"""Applies the hand-checked corrections in expected_parties_2027.json to the 2027 party files: parties the election article's headline list lacks, and leaders since replaced.
Safe to run again. build_legislature_parties writes its files through `corrected`.

  python -m ingestion.expected_parties_2027
"""
from __future__ import annotations

import json
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
CHANGES = ROOT / "ingestion" / "expected_parties_2027.json"
DATA = ROOT / "app" / "static" / "data"


def apply(parties: list[dict], change: dict) -> list[dict]:
    update = change.get("update", {})
    out = []
    for row in parties:
        fix = update.get(row["name"])
        stale = fix and all(row.get(k) == v for k, v in fix.get("was", {}).items())
        out.append({**row, **fix["now"]} if stale else dict(row))
    names, leaders = {row["name"] for row in out}, {row.get("leader") for row in out} - {None}
    return out + [{"outgoingSeats": None, **row} for row in change.get("add", []) if row["name"] not in names and row.get("leader") not in leaders]


def corrected(file_name: str, parties: list[dict]) -> list[dict]:
    """The party rows of one file with the checked corrections applied (build_legislature_parties writes through this, so its daily rebuild keeps them)."""
    change = json.loads(CHANGES.read_text(encoding="utf-8"))["files"].get(file_name)
    return apply(parties, change) if change else parties


def main() -> None:
    for name, change in json.loads(CHANGES.read_text(encoding="utf-8"))["files"].items():
        path = DATA / name
        data = json.loads(path.read_text(encoding="utf-8"))
        parties = apply(data["parties"], change)
        if parties != data["parties"]:
            atomic_write_json(path, {**data, "parties": parties})
            print(f"{name}: updated ({len(parties)} parties)")
        else:
            print(f"{name}: already current")


if __name__ == "__main__":
    main()
