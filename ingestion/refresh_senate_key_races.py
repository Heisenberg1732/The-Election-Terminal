"""Flag polling-based Senate toss-ups using existing polls; never fetch polls.

python -m ingestion.refresh_senate_key_races [--apply] [--as-of YYYY-MM-DD]
Existing editorial key-race flags are retained. Only evidence-backed additions
are written to the database and the curated CSV so future reloads preserve them.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date
import json
from pathlib import Path

from sqlalchemy.orm import joinedload

from app.db import SessionLocal
from app.models.election import ElectionType, Office, OfficeType, Race, State
from app.services.polling_service import average_polling

ROOT = Path(__file__).resolve().parents[1]
WINDOW_DAYS = 30
TOSSUP_MARGIN_PP = 3.0


def classify(db, race: Race, as_of: date) -> dict:
    """A competitive polling label, never a race call or a win probability."""
    result = {"race_id": race.id, "office_id": race.office_id, "is_tossup": False,
              "as_of": as_of.isoformat(), "window_days": WINDOW_DAYS,
              "threshold_pp": TOSSUP_MARGIN_PP}
    polling = average_polling(db, race, as_of=as_of, window_days=WINDOW_DAYS)
    if not polling:
        return {**result, "reason": "No usable recent polling"}
    # A photo affects the presentation order of the existing average, not rank.
    # For ranked-choice races use the final-round average when available.
    use_final = bool(polling["final_round"])
    ranked = sorted(polling["final_round"] or polling["averaged"], key=lambda c: -c["avg_pct"])
    if len(ranked) < 2:
        return {**result, "reason": "Fewer than two active polled candidates"}
    top = ranked[:2]
    ids = {cid for cid, c in polling["candidates_by_id"].items() if c.name in {x["name"] for x in top}}
    paired = [p for p in polling["polls"]
              if ids.issubset(polling["adjusted_by_poll"][p.id])
              and (p.rcv_stage == "FINAL_ROUND" if use_final else p.rcv_stage not in {"ROUND_1", "ROUND_2", "ROUND_3", "FINAL_ROUND"})]
    pollsters = {" ".join(p.pollster.casefold().split()) for p in paired}
    gap = (top[0]["avg_pct"] - top[1]["avg_pct"]) * 100
    result.update(candidates=[{"name": c["name"], "party": c["party"], "average_pct": c["avg_pct"] * 100} for c in top],
                  margin_pp=gap, paired_polls=len(paired), pollsters=len(pollsters),
                  latest_poll=max((p.field_end_date.isoformat() for p in paired), default=None),
                  ranked_choice_final=use_final, sources=sorted({p.source_url for p in paired}))
    if len(pollsters) < 2:
        return {**result, "reason": "Insufficient recent polling from distinct pollsters"}
    return {**result, "is_tossup": gap <= TOSSUP_MARGIN_PP + 1e-9,
            "reason": "Within polling toss-up threshold" if gap <= TOSSUP_MARGIN_PP + 1e-9 else "Outside polling toss-up threshold"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    parser.add_argument("--election-date", type=date.fromisoformat, default=date(2026, 11, 3))
    args = parser.parse_args()
    csv_path = ROOT / "ingestion/key_races.csv"
    with csv_path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames
        rows = list(reader)
    report = []
    with SessionLocal() as db:
        states = {s.fips: s.abbr for s in db.query(State).all()}
        races = db.query(Race).join(Office).options(joinedload(Race.office), joinedload(Race.candidates)).filter(
            Office.type == OfficeType.SENATE, Race.election_type == ElectionType.GENERAL,
            Race.election_date == args.election_date).all()
        for race in races:
            entry = {"state": states[race.office.state_fips], **classify(db, race, args.as_of)}
            entry["previously_key"] = bool(race.office.is_key_race)
            report.append(entry)
            if not args.apply or not entry["is_tossup"]:
                continue
            race.office.is_key_race = True
            row = next((r for r in rows if r["state_abbr"] == entry["state"] and r["office_type"] == "SENATE" and not r["district"]), None)
            if row is None:
                row = {k: "" for k in fields}
                rows.append(row)
            row.update(state_abbr=entry["state"], office_type="SENATE", district="", is_key="true",
                       notes=f"Polling toss-up as of {args.as_of}: {entry['margin_pp']:.2f} pp gap in existing {WINDOW_DAYS}-day weighted average; {entry['paired_polls']} paired polls from {entry['pollsters']} pollsters. Threshold <= {TOSSUP_MARGIN_PP:g} pp. Existing editorial flags elsewhere retained.",
                       source_url=entry["sources"][0])
        if args.apply:
            staged = csv_path.with_suffix(".csv.tmp")
            with staged.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            staged.replace(csv_path)
            db.commit()
    report.sort(key=lambda r: r["state"])
    target = ROOT / "output/audits/senate_polling_key_races.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"applied": args.apply, "as_of": args.as_of.isoformat(), "races": report}, indent=2), encoding="utf-8")
    for r in report:
        print(r["state"], "TOSS-UP" if r["is_tossup"] else "--", round(r.get("margin_pp", 0), 2), r["reason"])


if __name__ == "__main__":
    main()
