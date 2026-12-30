"""Put the shares in the results files already on disk right, from their own vote counts (owner, 2026-12-30). No download, safe to run again.

    python -m ingestion.tidy_shares            # says what it would change
    python -m ingestion.tidy_shares --apply    # writes; run it on the server too, where the live files are

The builders work shares out this way themselves; this is for files they wrote before. What each repair does:
- lists whose source divided by blank or spoilt ballots as well (Serbia, Latvia, Russia's districts, Spain's Congress, Denmark, British Columbia): shares of the votes for the lists;
- Scotland and Wales: an "Others" row for the official valid votes no listed party has;
- Australia: the national and state first preferences added up again from every division (the list had been cut short);
- every other file: share_guard.tidy, which only moves a last digit where the figures miss 100 by rounding. Lists it still reports are for their builder.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from app.services import share_guard, vote_shares
from ingestion import germany_statewide_votes
from ingestion.atomic_write import atomic_write_json

DATA = Path(__file__).resolve().parents[1] / "app/static/data"


def _lists(node, keys: tuple[str, ...]):
    """Every list of rows held under one of `keys`, anywhere in `node`."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in keys and isinstance(value, list) and value and all(isinstance(row, dict) for row in value):
                yield node, value
            else:
                yield from _lists(value, keys)
    elif isinstance(node, list):
        for value in node:
            yield from _lists(value, keys)


def germany_lists(data):
    """Constituency lists whose printed shares (rounded to one decimal by the source) agree with their votes: worked out again from the votes, so they add to 100.
    A list that does not agree is for the scraper, which has the source's totals."""
    for feature in data.get("features", []):
        properties = feature.get("properties", {})
        for name in ("candidates", "party_list"):
            rows = properties.get(name) or []
            if not rows or any(row.get("votes") is None or row.get("pct") is None for row in rows):
                continue
            listed = sum(row["votes"] for row in rows)
            if listed and all(abs(row["pct"] - row["votes"] / listed) <= germany_statewide_votes.TYPO for row in rows):
                stated = vote_shares.shares({index: row["votes"] for index, row in enumerate(rows)})
                for index, row in enumerate(rows):
                    row["pct"] = round(stated[index] / 100, 4)


def serbia(data):
    vote_shares.restate(data)


def latvia(data):
    for _, rows in _lists(data, ("parties",)):
        vote_shares.restate_rows(rows)


def russia(data):
    if isinstance(data.get("federalDistrict"), list):
        vote_shares.restate_rows(data["federalDistrict"])
    for _, rows in _lists([data.get("regions"), data.get("disputedTerritoryConstituencies")], ("candidates",)):
        if all(row.get("votes") is not None for row in rows):
            vote_shares.restate_rows(rows)


def spain(data):
    for _, rows in _lists(data.get("congress"), ("parties",)):
        vote_shares.restate_rows(rows, pct_key="votePct")


def denmark(data):
    for _, rows in _lists(data, ("parties",)):
        vote_shares.restate_rows(rows)


def bc(data):
    for riding in data.get("ridings", {}).values():
        rows = riding.get("candidates") or []
        listed = sum(row.get("votes") or 0 for row in rows)
        if not listed or riding.get("totalValidVotes", listed) > listed:      # a candidate is missing: rebuild the file, never scale the others up to 100
            continue
        vote_shares.restate_rows(rows, pct_key="votePct")
        ranked = sorted(rows, key=lambda r: -r["votes"])
        if len(ranked) > 1:
            riding["margin"] = round(ranked[0]["votePct"] - ranked[1]["votePct"], 2)


def australia(data):
    divisions = list(data.get("divisions", {}).values())
    if not divisions:
        return
    for name, area in [(None, data.get("national"))] + list(data.get("states", {}).items()):
        if not area:
            continue
        votes: Counter = Counter()
        for division in divisions:
            if name is None or division["state"] == name:
                for candidate in division["candidates"]:
                    votes[candidate["partyAb"]] += candidate["votes"]
        stated = vote_shares.shares(votes)
        area["firstPrefs"] = [{"partyAb": party, "votes": count, "pct": stated[party], "seats": area.get("seats", {}).get(party, 0)} for party, count in votes.most_common()]


def scotland(data):
    from ingestion.enrich_parliamentary_vote_totals import SCOTLAND_OTHERS

    for region in data.values():
        if region.get("totalRegionalVotes"):
            region["parties"] = vote_shares.add_others(region["parties"], region["totalRegionalVotes"], row=SCOTLAND_OTHERS, votes_key="regionalVotes", pct_key="regionalPct")


def wales(data):
    from ingestion.enrich_parliamentary_vote_totals import WALES_OTHERS

    for constituency in data.values():
        if constituency.get("totalValidVotes"):
            constituency["parties"] = vote_shares.add_others(constituency["parties"], constituency["totalValidVotes"], row=WALES_OTHERS)


REPAIRS = {
    "serbia_election_results.json": serbia,
    "serbia_presidential_results.json": serbia,
    "latvia_results.json": latvia,
    "russia_duma_results.json": russia,
    "spain_election_results.json": spain,
    "denmark_national_results.json": denmark,
    "denmark_results.json": denmark,
    "denmark_opstillingskreds_results.json": denmark,
    "bc_election_2026.json": bc,
    "australia_election_results.json": australia,
    "scotland_parliament_region_results.json": scotland,
    "senedd_constituency_results.json": wales,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    for state in germany_statewide_votes.apply_to_files(args.apply):
        print(f"germany_{state}_constituencies.geojson: {'changed' if args.apply else 'would change'}")
    for path in sorted(DATA.glob("*.json")) + sorted(DATA.glob("*.geojson")):
        if "poll" in path.name:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        before = json.dumps(data, sort_keys=True)
        repair = REPAIRS.get(path.name)
        if path.name.startswith("germany_") and path.name.endswith("_constituencies.geojson"):
            repair = germany_lists
        if repair:
            repair(data)
        wrong = share_guard.tidy(data, path.name)
        changed = json.dumps(data, sort_keys=True) != before
        if changed and args.apply:
            atomic_write_json(path, data)
        if changed or wrong:
            print(f"{path.name}: {'changed' if args.apply else 'would change' if changed else 'unchanged'}" if changed else f"{path.name}: unchanged",
                  f"-- still off: {len(wrong)} list(s), e.g. {wrong[:2]}" if wrong else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
