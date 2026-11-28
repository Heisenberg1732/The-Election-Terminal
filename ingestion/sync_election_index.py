"""Pulls the Global Election Index's (https://electionindex.org, CC BY 4.0)
record of every US state's 2026 general election into
ingestion/election_index_us_2026.csv, and cross-checks its poll-close times
against this app's own election_calendar.

What the app takes from it (and what it deliberately doesn't):
- final_by / final_from: the legally-announced canvass/certification window
  per state (with the statute cited in `basis`) -- used by live_updater to
  time its one-time "final check" per state instead of a flat 30 days (see
  app/services/certification_windows.py).
- polls_close_utc: used ONLY as an independent cross-check on the Nov 3
  calendar rows -- never written into the PollClose table. The calendar
  stays sourced from each Secretary of State (CLAUDE.md); a mismatch is a
  prompt to re-verify the calendar row, not an instruction to overwrite it.
- NOT used: its results-source URLs (only a few states have one; they're
  research leads, verified by hand -- see improvements.txt), or its stale
  flag as truth (many records are simply "not re-verified for N days").

    python -m ingestion.sync_election_index            # refresh the CSV
    python -m ingestion.sync_election_index --check    # also cross-check the calendar
"""
from __future__ import annotations

import argparse
import csv
import sys
from datetime import date, datetime
from pathlib import Path

import httpx

API = "https://electionindex.org/v1/elections"
OUT = Path(__file__).resolve().parent / "election_index_us_2026.csv"
STATES = (
    "AK AL AR AZ CA CO CT DE FL GA HI IA ID IL IN KS KY LA MA MD ME MI MN MO MS MT NC ND NE NH NJ NM NV "
    "NY OH OK OR PA RI SC SD TN TX UT VA VT WA WI WV WY"
).split()
FIELDS = [
    "state_abbr", "race", "polls_close_utc", "final_from_utc", "final_by_utc", "final_confidence",
    "last_verified_at", "index_stale", "source_url",
]


def _fix_mojibake(text: str | None) -> str | None:
    """The API serves some prose double-encoded ("Â§" for "§"); undo that
    when (and only when) the round trip is clean."""
    if not text:
        return text
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def fetch_state(client: httpx.Client, abbr: str) -> list[dict]:
    resp = client.get(f"{API}/us-midterms-2026-{abbr.lower()}")
    resp.raise_for_status()
    record = resp.json()["data"]
    rows = []
    for race in record["races"]:
        final = race.get("final_expected") or {}
        rows.append({
            "state_abbr": abbr,
            "race": race["id"],
            "polls_close_utc": race.get("polls_close_utc") or "",
            "final_from_utc": final.get("from") or "",
            "final_by_utc": final.get("by") or "",
            "final_confidence": final.get("confidence") or "",
            "last_verified_at": record.get("last_verified_at") or "",
            "index_stale": "true" if record.get("stale") else "false",
            "source_url": record.get("url") or "",
        })
    return rows


def refresh() -> list[dict]:
    rows: list[dict] = []
    with httpx.Client(timeout=20.0, headers={"User-Agent": "election-terminal-sync/1.0"}) as client:
        for abbr in STATES:
            rows.extend(fetch_state(client, abbr))
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} race rows for {len(STATES)} states -> {OUT}")
    return rows


def cross_check(rows: list[dict]) -> int:
    """Compares the Index's per-race polls_close_utc against this app's
    effective LAST close for the same state on Nov 3. Returns the mismatch
    count. The Index reports one instant per race; for a split-timezone
    state that is the instant polls have closed everywhere, i.e. the app's
    last region close -- compared against that, not the progressive first."""
    from app.db import SessionLocal
    from app.models.election import PollClose, State
    from app.services import calendar_service

    mismatches = 0
    db = SessionLocal()
    try:
        fips_by_abbr = {s.abbr: s.fips for s in db.query(State).all()}
        for abbr in STATES:
            pcs = (
                db.query(PollClose)
                .filter(PollClose.state_fips == fips_by_abbr[abbr], PollClose.election_date == date(2026, 11, 3))
                .all()
            )
            closes = calendar_service.poll_close_datetimes(date(2026, 11, 3), pcs)
            if not closes:
                print(f"{abbr}: no calendar row for 2026-11-03")
                mismatches += 1
                continue
            ours = max(closes)
            theirs = {r["polls_close_utc"] for r in rows if r["state_abbr"] == abbr and r["polls_close_utc"]}
            for raw in sorted(theirs):
                idx = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if idx != ours:
                    mismatches += 1
                    print(f"{abbr}: calendar last close {ours.isoformat()} != Index {idx.isoformat()}")
    finally:
        db.close()
    print(f"cross-check: {mismatches} mismatch(es)")
    return mismatches


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="cross-check poll-close times against the calendar")
    args = parser.parse_args()
    rows = refresh()
    if args.check:
        cross_check(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
