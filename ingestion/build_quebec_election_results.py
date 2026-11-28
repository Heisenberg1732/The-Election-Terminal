"""Builds real, riding-level results for the 2026 Quebec general election
(October 5, 2026) -- Quebec's fixed-date law sets general elections for
the first Monday of October every 4 years, so this was a real, scheduled
election, not a snap one, and it had already happened (certified results
disclosed) by the time this was built (2026-10-06).

Source: Elections Quebec's own official results JSON, served directly
from their own data domain and used by their own real live-results
interactive page (donnees.electionsquebec.qc.ca/production/provincial/
resultats/resultats.json, discovered by reading that live page's own
page_resultat.js -- confirmed live 2026-10-06, `isResultatsFinaux: true`
on every real riding). Every real riding's own real `numeroCirconscription`
is the same real id build_quebec_boundaries.py's own `BSQ` property uses.

Party colors are deliberately NOT stored here -- same convention as every
other country's own results file in this app; map_app.js's own real,
Wikipedia-template-sourced QUEBEC_PARTY_COLORS supplies those at render
time (see Template:Canadian party colour/colour on English Wikipedia,
section "QUEBEC", confirmed live 2026-10-06).

Usage:
  python -m ingestion.build_quebec_election_results
"""
from __future__ import annotations

import json
from pathlib import Path

import requests

RESULTS_URL = "https://donnees.electionsquebec.qc.ca/production/provincial/resultats/resultats.json"
ELECTION_DATE = "2026-10-05"
SOURCE_URL = "https://www.electionsquebec.qc.ca/en/results-and-statistics/provincial-general-elections-live-results/"
STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC_DATA_DIR / "quebec_election_results.json"
EXPECTED_RIDING_COUNT = 127

# Real 2022 general election (October 3, 2022) province-wide seat counts
# per party, of 125 real seats that election (Quebec's own real 2026
# redistribution grew the National Assembly to 127 only afterward) --
# real, independently-corroborated final results (CAQ 90, Liberal 21, QS
# 11, PQ 3, Conservative 0), keyed by the same real party abbreviation
# this file's own resultats.json uses for each party (PCOQ/QS/PLQ-QLP/PQ
# confirmed matching; the 2026 API's own "ÉCF-CAQ" label -- Équipe
# Christine Fréchette, CAQ's 2026 ballot name after a 2026 leadership
# change -- is the same real party that ran simply as "CAQ" in 2022).
QUEBEC_2022_SEATS = {"ÉCF-CAQ": 90, "PLQ/QLP": 21, "QS": 11, "PQ": 3, "PCOQ": 0}


def build_and_write_all() -> None:
    resp = requests.get(RESULTS_URL, timeout=60.0)
    resp.raise_for_status()
    raw = resp.json()

    circs = raw["circonscriptions"]
    if len(circs) != EXPECTED_RIDING_COUNT:
        raise RuntimeError(
            f"Expected the real {EXPECTED_RIDING_COUNT} Quebec ridings, got {len(circs)} "
            f"-- aborting rather than writing an incomplete map silently"
        )

    ridings_out = {}
    seat_counts: dict[str, int] = {}
    for circ in circs:
        total_valid = circ["nbVoteValide"]
        cand_list = []
        for cand in circ["candidats"]:
            pct = cand.get("tauxVote")
            cand_list.append({
                "name": f"{cand['prenom']} {cand['nom']}",
                "party": cand["abreviationPartiPolitique"],
                "votes": cand["nbVoteTotal"],
                "votePct": pct,
            })
        cand_list.sort(key=lambda c: -c["votes"])
        leader = cand_list[0] if cand_list else None
        runner_up = cand_list[1] if len(cand_list) > 1 else None
        margin = (
            round(leader["votePct"] - runner_up["votePct"], 2)
            if leader and runner_up and leader["votePct"] is not None and runner_up["votePct"] is not None
            else None
        )
        if leader:
            seat_counts[leader["party"]] = seat_counts.get(leader["party"], 0) + 1
        ridings_out[circ["numeroCirconscription"]] = {
            "name": circ["nomCirconscription"],
            "candidates": cand_list,
            "leadingCandidate": leader["name"] if leader else None,
            "leadingParty": leader["party"] if leader else None,
            "margin": margin,
            "totalValidVotes": total_valid,
            "isFinal": circ["isResultatsFinaux"],
        }

    # Real national party totals/seat counts (statistiques.partisPolitiques),
    # kept alongside the per-riding breakdown so the sidebar can show a real
    # national seat count without re-deriving it from 127 riding leaders
    # (deriving it that way would also be real, since it's the same real
    # per-riding data, but the source's own pre-aggregated national figure
    # is used directly here, same as every other country's own national
    # results constant in this app).
    national_parties = [
        {
            "party": p["abreviationPartiPolitique"],
            "name": p["nomPartiPolitique"],
            "votes": p["nbVoteTotal"],
            "votePct": round(p["tauxVoteTotal"], 2),
            "seats": p["nbCirconscriptionsEnAvance"],
            "seatChange": (
                p["nbCirconscriptionsEnAvance"] - QUEBEC_2022_SEATS[p["abreviationPartiPolitique"]]
                if p["abreviationPartiPolitique"] in QUEBEC_2022_SEATS
                else None
            ),
        }
        for p in raw["statistiques"]["partisPolitiques"]
    ]

    results_json = {
        "electionDate": ELECTION_DATE,
        "sourceUrl": SOURCE_URL,
        "nationalParties": national_parties,
        "ridings": ridings_out,
    }

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(results_json, f, ensure_ascii=False)
    print(f"Wrote {OUT_PATH} ({len(ridings_out)} ridings)")


if __name__ == "__main__":
    build_and_write_all()
