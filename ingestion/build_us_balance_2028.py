"""The seat bars over the 2028 U.S. Senate and House maps: how many seats each party keeps without an election, and how many are on the 2028 ballot.

Senate: the chamber as the 2026 election left it (the 2026 baseline's seats not up, plus the seats each party won, counted from this database's 2026 calls), less the seats on the 2028 ballot by
the party that holds each one now (the "Race summary" table of Wikipedia's 2028 Senate elections article, which names every seat's holder and party; the Tennessee special included).
House: all 435 seats are on the ballot, so neither party keeps any.

Writes app/static/data/us_senate_balance_2028.json and us_house_balance_2028.json, in the shape the 2026 bar files have. Refuses to write figures that do not add up to the chamber.
Run again whenever a seat changes hands: python -m ingestion.build_us_balance_2028
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.build_us_2028 import SENATE_PAGE, WIKI, clean, fetch, rows_of, section_text

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"


def holders(summary: str) -> list[str]:
    """The party holding each seat on the ballot ('DEM', 'REP' or 'OTHER'), one per row of the summary table: the first party cell after the seat's name."""
    found = []
    for row in rows_of(summary):
        if not re.search(r"^!\s*\[\[[^\]|]*\|[^\]]+\]\]", row.strip(), re.M):
            continue
        cell = re.search(r"\{\{[Pp]arty shading/([^}|]+)\}\}", row)
        if not cell:
            raise RuntimeError(f"no holder named in: {row.strip()[:120]!r}")
        party = cell.group(1).strip().lower()
        found.append("DEM" if party.startswith("democrat") else "REP" if party.startswith("republican") else "OTHER")
    return found


def senate_balance(baseline_2026: dict, called_dem: int, called_rep: int, called_other: int, up_holders: list[str]) -> dict:
    after = {"DEM": baseline_2026["democratic"]["notUp"] + called_dem, "REP": baseline_2026["republican"]["notUp"] + called_rep}
    total, up = baseline_2026["totalSeats"], Counter(up_holders)
    after_other = total - after["DEM"] - after["REP"]
    if called_dem + called_rep + called_other != baseline_2026["seatsUp"] or after_other != called_other:
        raise RuntimeError("the 2026 chamber is not settled or does not add up; not writing a 2028 bar")
    blocks = {key: {"before": after[code], "up": up[code], "notUp": after[code] - up[code]} for key, code in (("democratic", "DEM"), ("republican", "REP"))}
    blocks["other"] = {"before": after_other, "up": up["OTHER"], "notUp": after_other - up["OTHER"]}
    balance = {"year": 2028, "totalSeats": total, "seatsUp": len(up_holders), "majoritySeats": baseline_2026["majoritySeats"], **blocks}
    if sum(b["notUp"] for b in blocks.values()) + len(up_holders) != total or min(b["notUp"] for b in blocks.values()) < 0:
        raise RuntimeError(f"the 2028 figures do not add up: {balance}")
    return balance


def house_balance(baseline_2026: dict) -> dict:
    total = baseline_2026["totalSeats"]
    return {"year": 2028, "totalSeats": total, "seatsUp": total, "majoritySeats": baseline_2026["majoritySeats"],
            "democratic": {"before": None, "up": None, "notUp": 0}, "republican": {"before": None, "up": None, "notUp": 0}}


def main() -> None:
    from app.db import SessionLocal
    from app.models.election import OfficeType
    from app.services import election_night_summary

    baseline = json.loads((DATA / "us_senate_balance.json").read_text(encoding="utf-8"))
    db = SessionLocal()
    try:
        calls = election_night_summary.seat_accounting(db, OfficeType.SENATE)
    finally:
        db.close()
    up = holders(section_text(clean(fetch(SENATE_PAGE)), "Race summary"))
    if not 34 <= len(up) <= 36:
        raise RuntimeError(f"{len(up)} seats on the 2028 ballot read; expected the Class 3 seats and any special")
    senate = senate_balance(baseline, calls.called_dem, calls.called_rep, calls.called_other, up)
    senate["source"] = f"Holders of the seats on the 2028 ballot: {WIKI}{SENATE_PAGE.replace(' ', '_')}; the rest of the chamber: this site's 2026 calls. Read {date.today().isoformat()}."
    atomic_write_json(DATA / "us_senate_balance_2028.json", senate)
    atomic_write_json(DATA / "us_house_balance_2028.json", house_balance(json.loads((DATA / "us_house_balance.json").read_text(encoding="utf-8"))))
    print(json.dumps(senate, indent=1))


if __name__ == "__main__":
    main()
