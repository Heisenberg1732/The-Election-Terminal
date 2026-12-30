"""Builds app/static/data/bc_election_2026.json -- live riding-level results for
British Columbia's 2026 provincial general election (October 24, 2026), from
Elections BC's election-night reporting pages (see
app/services/bc_enr_client.py for the source, what was verified against a real
2024 page, and what could not be checked before the election).

The output has the same shape as bc_election_results.json (the certified 2024
result, which stays as the historical baseline and is what the map shows until
this file exists), plus live fields: as-of time, ballot-box progress, and
whether the count is final. Ridings are keyed by Elections BC's three-letter
riding code, the same id bc_ridings.geojson uses, found by matching riding
names against the 2024 file.

No race calls are published by Elections BC, so a candidate is only marked
"elected" once the count is final; before that the riding has a leader.

Nothing is written unless a results page was found and it parsed into riding
rows. The previous file is kept if a later run fails.

A file written by --finalize (`"finalized": true`) is never refreshed again: the recurring updater leaves it exactly as it was. Finalizing records Elections BC's initial count as the
result (each riding's leader becomes its winner) without waiting for the final count Elections BC schedules for November 6; the file's `finalNote` says so.

Usage:
  python -m ingestion.build_bc_live_results             # refresh unless finalized
  python -m ingestion.build_bc_live_results --finalize  # one last fetch, then freeze the file as the final result
  python -m ingestion.build_bc_live_results --certified # replace a frozen file with Elections BC's completed final count and the judicial recounts
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from app.services import bc_enr_client as client
from app.services import vote_shares
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC_DATA_DIR / "bc_election_2026.json"
BASELINE_PATH = STATIC_DATA_DIR / "bc_election_results.json"
EXPECTED_RIDING_COUNT = 93


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def load_baseline() -> dict:
    with open(BASELINE_PATH, encoding="utf-8") as f:
        return json.load(f)


def _stage_complete(value: str | None) -> bool:
    return bool(value) and value.strip().lower() == "complete"


def build_results(page: client.BcPage, source_url: str, baseline: dict) -> dict:
    abbrev_by_name = {_norm(r["name"]): code for code, r in baseline["ridings"].items()}
    is_final = _stage_complete(page.final_count) and (page.pct_boxes_reporting or 0) >= 100

    ridings_out: dict[str, dict] = {}
    unmatched: list[str] = []
    for riding in page.ridings:
        code = abbrev_by_name.get(_norm(riding.name))
        if code is None:
            unmatched.append(riding.name)
            continue
        total = riding.total_valid_votes
        if total is None:
            total = sum(c.votes for c in riding.candidates)
        ranked = sorted(riding.candidates, key=lambda c: -c.votes)
        have_votes = total > 0
        cands = []
        # Shares are of the valid votes. Elections BC's own column also divides by the rejected ballots, so a riding's candidates never add to 100 there.
        stated = vote_shares.shares(dict(enumerate(c.votes for c in ranked)))
        for i, c in enumerate(ranked):
            pct = stated[i]
            cands.append({
                "name": c.name,
                "party": c.party,
                "votes": c.votes,
                "votePct": pct,
                "elected": bool(is_final and have_votes and i == 0),
            })
        leader = cands[0] if have_votes else None
        runner_up = cands[1] if have_votes and len(cands) > 1 else None
        margin = (
            round(leader["votePct"] - runner_up["votePct"], 2)
            if leader and runner_up and leader["votePct"] is not None and runner_up["votePct"] is not None
            else None
        )
        boxes = {}
        if riding.advance_boxes:
            boxes["advance"] = {"reported": riding.advance_boxes[0], "total": riding.advance_boxes[1]}
        if riding.final_day_boxes:
            boxes["finalDay"] = {"reported": riding.final_day_boxes[0], "total": riding.final_day_boxes[1]}
        reported = sum(b["reported"] for b in boxes.values())
        total_boxes = sum(b["total"] for b in boxes.values())
        ridings_out[code] = {
            "name": baseline["ridings"][code]["name"],
            "candidates": cands,
            "leadingCandidate": leader["name"] if leader else None,
            "leadingParty": leader["party"] if leader else None,
            "margin": margin,
            "totalValidVotes": total,
            "boxes": boxes,
            "outOfDistrict": riding.out_of_district,
            "pctReporting": round(reported / total_boxes * 100, 2) if total_boxes else None,
        }

    if not ridings_out:
        raise RuntimeError("The page parsed but none of its ridings matched Elections BC's 93 known ridings")
    if len(ridings_out) != EXPECTED_RIDING_COUNT:
        # a partial page is still real data, but say so rather than hide it
        print(f"Warning: {len(ridings_out)} of {EXPECTED_RIDING_COUNT} ridings on the page; unmatched: {unmatched}")

    seats: dict[str, int] = defaultdict(int)
    for r in ridings_out.values():
        if r["leadingParty"]:
            seats[r["leadingParty"]] += 1
    previous = baseline.get("seats", {})
    seats_with_change = {
        party: {"seats": n, "seatChange": n - previous.get(party, 0) if party in previous else None}
        for party, n in seats.items()
    }
    return {
        "electionDate": client.ELECTION_DATE,
        "sourceUrl": source_url,
        "live": True,
        "isFinal": is_final,
        "asOf": page.as_of,
        "pctBoxesReporting": page.pct_boxes_reporting,
        "turnoutPct": page.turnout_pct,
        "totalValidVotes": page.total_valid_votes if page.total_valid_votes is not None else sum(r["totalValidVotes"] for r in ridings_out.values()),
        "registeredVoters": page.registered_voters,
        "stages": {"initialCount": page.initial_count, "finalCount": page.final_count},
        "ridingsReporting": len(ridings_out),
        # ridings led (or, once the count is final, won) by each party
        "seats": dict(seats),
        "seatsWithChange": seats_with_change,
        "ridings": ridings_out,
    }


# The two ridings the Supreme Court of British Columbia recounted after the final count (Elections BC, "Ladysmith-Oceanside and Kelowna Centre Judicial Recounts
# Complete", November 2026). The results page itself still shows the pre-recount figures.
RECOUNT_SOURCE = "https://elections.bc.ca/news/ladysmith-oceanside-and-kelowna-centre-judicial-recounts-complete"
OFFICIAL_RECOUNTS = {
    "Ladysmith-Oceanside": {"Stephanie Higginson": 14352, "Kris McNichol": 14305, "Charlene Smylie": 3617},
    "Kelowna Centre": {"Bill Desrosiers": 938, "Kristina Loewen": 11690, "Loyal Wooldridge": 11644},
}
CERTIFIED_NOTE = ("Held October 24, 2026. Elections BC's completed final count ({as_of}), with the judicial recounts of Kelowna Centre and Ladysmith-Oceanside.")


def apply_recounts(data: dict) -> dict:
    """Puts the recounted ridings' figures into `data`. A riding whose candidates are not exactly the announcement's is an error: a figure never lands on the wrong person."""
    for name, votes in OFFICIAL_RECOUNTS.items():
        riding = next((r for r in data["ridings"].values() if r["name"] == name), None)
        if riding is None or {c["name"] for c in riding["candidates"]} != set(votes):
            raise RuntimeError(f"{name}: the page's candidates do not match the recount announcement")
        if riding["leadingCandidate"] != max(votes, key=votes.get):
            raise RuntimeError(f"{name}: the recount's winner differs from the final count's; check the seat totals by hand")
        previous_total = riding["totalValidVotes"]
        total = sum(votes.values())
        for cand in riding["candidates"]:
            cand["votes"] = votes[cand["name"]]
        vote_shares.restate_rows(riding["candidates"], pct_key="votePct")
        riding["candidates"].sort(key=lambda c: -c["votes"])
        riding.update(totalValidVotes=total, margin=round(riding["candidates"][0]["votePct"] - riding["candidates"][1]["votePct"], 2), recountSource=RECOUNT_SOURCE)
        data["totalValidVotes"] += total - previous_total
    return data


def certify(data: dict) -> dict:
    """The completed final count plus the recounts, frozen. Refuses anything short of a complete final count."""
    if not data["isFinal"]:
        raise RuntimeError("Elections BC's final count is not complete on this page")
    apply_recounts(data)
    for riding in data["ridings"].values():
        riding["pctReporting"] = 100.0      # the final count is complete in every electoral district; its page lists no ballot-box progress
    data["finalized"] = True
    data["finalNote"] = CERTIFIED_NOTE.format(as_of=data.get("asOf"))
    return data


FINAL_NOTE = ("Held October 24, 2026. These are the final results as recorded by this app: Elections BC's initial count at {pct}% of ballot boxes, frozen as of {as_of}. "
              "The final count Elections BC holds on {final_count} is not applied.")


def finalize(data: dict) -> dict:
    """Freeze the file as the final result: every riding's leader is its winner, `isFinal` and `finalized` are true, and `finalNote` says exactly what the numbers are."""
    for riding in data["ridings"].values():
        for i, cand in enumerate(riding["candidates"]):
            cand["elected"] = bool(i == 0 and riding["totalValidVotes"])
    data["isFinal"] = True
    data["live"] = True
    data["finalized"] = True
    data["finalNote"] = FINAL_NOTE.format(pct=data.get("pctBoxesReporting"), as_of=re.sub(r"\s*Results update.*$", "", data.get("asOf") or "").strip() or "the last update", final_count=(data.get("stages") or {}).get("finalCount") or "a later date")
    return data


def main(finalize_now: bool = False, certified: bool = False) -> bool:
    """Fetch and write the live results. Returns False if there is nothing to
    write yet (no results page found, or no riding rows on it) or the file is finalized."""
    if OUT_PATH.exists() and not certified:
        try:
            if json.loads(OUT_PATH.read_text(encoding="utf-8")).get("finalized"):
                print("BC results are finalized; leaving the file as it is")
                return False
        except (OSError, ValueError):
            pass
    url = json.loads(OUT_PATH.read_text(encoding="utf-8"))["sourceUrl"] if certified else client.discover_candidate_url()
    if not url:
        print("No 2026 Elections BC results page found yet")
        return False
    page = client.fetch_page(url)
    if not page.ridings:
        print(f"Results page {url} has no riding rows yet")
        return False
    data = build_results(page, url, load_baseline())
    if certified:
        certify(data)
    elif finalize_now:
        finalize(data)
    atomic_write_json(OUT_PATH, data)
    print(f"Wrote {OUT_PATH.name} ({data['ridingsReporting']} ridings, seats={data['seats']}, as of {data['asOf']})")
    return True


if __name__ == "__main__":
    main(finalize_now="--finalize" in sys.argv, certified="--certified" in sys.argv)
