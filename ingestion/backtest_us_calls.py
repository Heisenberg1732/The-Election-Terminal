"""Replays the stored November 2026 counts through app/services/us_call_model.py: how often it would have called the wrong candidate, and how early it calls against the network
call on record. Read-only.   python -m ingestion.backtest_us_calls [--db PATH]"""
from __future__ import annotations

import argparse
import pickle
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from app.services import us_call_model as model

ROOT = Path(__file__).resolve().parent.parent


def replay(db_path: Path):
    db = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    races = db.execute("select r.id, r.called_at, r.call_basis, o.type, o.district, s.abbr from races r join offices o on o.id = r.office_id join states s on s.fips = o.state_fips "
                       "where r.election_date = '2026-11-03' and r.election_type = 'GENERAL' and o.type in ('SENATE','HOUSE','GOVERNOR') and coalesce(r.is_rcv,0) = 0 "
                       "and coalesce(o.seats,1) = 1").fetchall()
    out = []
    for race_id, called_at, basis, office, district, state in races:
        rows = db.execute("select timestamp, county_fips, candidate_id, votes, pct_reporting, reporting_basis from result_snapshots where race_id = ? order by timestamp, id", (race_id,)).fetchall()
        totals, counties, progress, steps, index = {}, {}, None, [], 0
        while index < len(rows):
            when = rows[index][0]
            changed = False
            while index < len(rows) and rows[index][0] == when:
                _, county, candidate, votes, share, kind = rows[index]
                index += 1
                if votes is None or kind == "counties_reporting":
                    continue
                if county is None:
                    totals[candidate], progress, changed = votes, share, True
                else:
                    entry = counties.setdefault(county, [{}, 0.0])
                    entry[0][candidate], entry[1] = votes, share
            if changed:
                found = model.assess({k: (v[0], v[1]) for k, v in counties.items()}, totals, progress)
                if found:
                    steps.append((datetime.fromisoformat(when), found))
        if not totals or len(totals) < 2 or max(totals.values()) <= 0:
            continue
        final = sorted(totals.values(), reverse=True)
        out.append(dict(race=race_id, label=f"{state} {office} {district or ''}".strip(), winner=max(totals, key=totals.get), margin=(final[0] - final[1]) / sum(final),
                        called_at=called_at, basis=basis, steps=steps))
    return out


def minutes(a: str, b: datetime) -> float:
    return (datetime.fromisoformat(a) - b).total_seconds() / 60


def score(races, shift, floor, hold, jump):
    wrong, ours, lead = [], 0, []
    for race in races:
        # A call is permanent on the site, so the FIRST one is what counts. A quiet count makes no new updates: the last one stands, so it is repeated after the hold.
        steps = race["steps"] + ([(race["steps"][-1][0] + timedelta(minutes=hold), race["steps"][-1][1])] if race["steps"] else [])
        first = model.confirmed(steps, shift, floor, hold, jump)
        if first is None:
            continue
        ours += 1
        if first[1] != race["winner"]:
            wrong.append((race["label"], round(race["margin"], 3)))
        elif race["called_at"] and race["basis"] == "NETWORK_PROJECTION":
            lead.append(minutes(race["called_at"], first[0]))          # positive: we would have been earlier than the network
    lead.sort()
    return wrong, ours, lead


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "election.db")
    parser.add_argument("--cache", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.cache and args.cache.exists():
        races = pickle.loads(args.cache.read_bytes())
    else:
        races = replay(args.db)
        if args.cache:
            args.cache.write_bytes(pickle.dumps(races))
    print(f"{len(races)} races replayed")
    for shift in (0.12, 0.14, 0.16, 0.20):
        for floor in (0.2, 0.35, 0.5):
            for hold in (0, 5, 10):
                wrong, ours, lead = score(races, shift, floor, hold, model.JUMP)
                earlier = sum(1 for x in lead if x > 0)
                print(f"shift {shift:.2f} floor {floor:.2f} hold {hold:2d}: called {ours:3d}, WRONG {len(wrong):2d}, earlier than network {earlier:3d} of {len(lead)}, "
                      f"median {lead[len(lead) // 2] if lead else 0:+.0f} min   {wrong[:3]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
