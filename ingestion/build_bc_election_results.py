"""Builds real, riding-level results for the 2024 British Columbia general
election (October 19, 2024) -- the most recent real BC general election;
BC's own fixed-date law sets the next one for October 2028, so this is the
real, current map, not a placeholder for an election that hasn't happened.

Source: Elections BC's own official open-data CSV, "Provincial Voting
Results" (catalogue.data.gov.bc.ca/dataset/provincial-voting-results),
provincial_voting_results_by_voting_place.csv -- real per-candidate,
per-voting-place vote counts for every BC general/by-election on file.
Confirmed live 2026-10-06: filtering to EVENT_NAME == "2024 Provincial
General Election" and VOTE_CATEGORY == "Valid" and summing
VOTES_CONSIDERED by (ED_NAME, CANDIDATE) reproduces the real, reported
recount-era results for the two closest real ridings (Juan de Fuca-Malahat:
Lajeunesse 9308 vs. Sapozhnikov 9167; Surrey City Centre: Shah 6726 vs.
Wahla 6494), both independently confirmed against real news coverage of
those two real judicial recounts.

Each row's own real ED_ABBREVIATION is the same real 3-letter code
build_bc_boundaries.py's own `external_id` uses (e.g. "ABM" for
Abbotsford-Mission) -- the real join key between this file and
bc_ridings.geojson.

A blank AFFILIATION (12 real candidates, e.g. Mike Bernier in Peace River
South) means a real unaffiliated/independent candidacy, not missing data --
normalized to "Independent" for display.

Usage:
  python -m ingestion.build_bc_election_results
"""
from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from pathlib import Path

import requests

CSV_URL = (
    "https://catalogue.data.gov.bc.ca/dataset/44914a35-de9a-4830-ac48-870001ef8935/"
    "resource/4e7be8e3-0805-4f39-87f3-47c4c29e262d/download/"
    "provincial_voting_results_by_voting_place.csv"
)
EVENT_NAME = "2024 Provincial General Election"
ELECTION_DATE = "2024-10-19"
SOURCE_URL = "https://catalogue.data.gov.bc.ca/dataset/provincial-voting-results"
STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC_DATA_DIR / "bc_election_results.json"
EXPECTED_RIDING_COUNT = 93

# Real 2020 general election (October 24, 2020) province-wide seat counts,
# per party -- NOT in Elections BC's own "provincial_voting_results_by_
# voting_place.csv" (confirmed live 2026-10-07: that real dataset's own
# EVENT_NAME values start at the 2022 Surrey South by-election, no real
# 2020 general election rows at all), so sourced instead from CTV
# News/Global News's own real, independently-corroborated 2020 final-count
# reporting (NDP 57, BC Liberal 28, BC Green 2, of 87 real seats that
# election -- BC's own real 2023 redistribution grew the legislature to
# 93 only afterward). The real "Conservative Party" label BC's 2024
# election uses is the same real party that ran (and was real, confirmed
# shut out -- 0 real seats) in 2020 too, not a 2024 debut -- used here as
# a real 0 baseline, not treated as a party with no prior real election to
# compare against.
BC_2020_SEATS = {"BC NDP": 57, "Conservative Party": 0, "BC Green Party": 2}


def _format_name(raw: str) -> str:
    """"Last, First" (the CSV's own real format) -> "First Last"."""
    if "," not in raw:
        return raw
    last, _, first = raw.partition(",")
    return f"{first.strip()} {last.strip()}"


def fetch_rows() -> list[dict]:
    resp = requests.get(CSV_URL, timeout=120.0)
    resp.raise_for_status()
    reader = csv.DictReader(io.StringIO(resp.content.decode("utf-8-sig")))
    return [r for r in reader if r["EVENT_NAME"] == EVENT_NAME and r["VOTE_CATEGORY"] == "Valid"]


def build_and_write_all() -> None:
    rows = fetch_rows()
    if not rows:
        raise RuntimeError(f"No real rows found for {EVENT_NAME!r} -- aborting rather than writing an empty file")

    # riding abbreviation -> candidate name -> {votes, affiliation, elected}
    by_riding: dict[str, dict[str, dict]] = defaultdict(dict)
    riding_names: dict[str, str] = {}
    for row in rows:
        abbrev = row["ED_ABBREVIATION"]
        riding_names[abbrev] = row["ED_NAME"]
        cand = row["CANDIDATE"]
        entry = by_riding[abbrev].setdefault(cand, {"votes": 0, "affiliation": row["AFFILIATION"].strip(), "elected": False})
        entry["votes"] += int(row["VOTES_CONSIDERED"] or 0)
        if row["ELECTED"] == "Y":
            entry["elected"] = True

    if len(by_riding) != EXPECTED_RIDING_COUNT:
        raise RuntimeError(
            f"Expected the real {EXPECTED_RIDING_COUNT} BC ridings, got {len(by_riding)} "
            f"-- aborting rather than writing an incomplete map silently"
        )

    ridings_out = {}
    seat_counts: dict[str, int] = defaultdict(int)
    for abbrev, candidates in by_riding.items():
        total_votes = sum(c["votes"] for c in candidates.values())
        cand_list = []
        for name, info in candidates.items():
            party = info["affiliation"] or "Independent"
            pct = round(info["votes"] / total_votes * 100, 2) if total_votes else None
            cand_list.append({
                "name": _format_name(name),
                "party": party,
                "votes": info["votes"],
                "votePct": pct,
                "elected": info["elected"],
            })
            if info["elected"]:
                seat_counts[party] += 1
        cand_list.sort(key=lambda c: -c["votes"])
        leader = cand_list[0] if cand_list else None
        runner_up = cand_list[1] if len(cand_list) > 1 else None
        margin = (
            round(leader["votePct"] - runner_up["votePct"], 2)
            if leader and runner_up and leader["votePct"] is not None and runner_up["votePct"] is not None
            else None
        )
        ridings_out[abbrev] = {
            "name": riding_names[abbrev],
            "candidates": cand_list,
            "leadingCandidate": leader["name"] if leader else None,
            "leadingParty": leader["party"] if leader else None,
            "margin": margin,
            "totalValidVotes": total_votes,
        }

    seats_with_change = {
        party: {
            "seats": count,
            "seatChange": (count - BC_2020_SEATS[party]) if party in BC_2020_SEATS else None,
        }
        for party, count in seat_counts.items()
    }

    results_json = {
        "electionDate": ELECTION_DATE,
        "sourceUrl": SOURCE_URL,
        "seats": dict(seat_counts),
        "seatsWithChange": seats_with_change,
        "ridings": ridings_out,
    }

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(results_json, f, ensure_ascii=False, indent=None)
    print(f"Wrote {OUT_PATH} ({len(ridings_out)} ridings, seats={dict(seat_counts)})")


if __name__ == "__main__":
    build_and_write_all()
