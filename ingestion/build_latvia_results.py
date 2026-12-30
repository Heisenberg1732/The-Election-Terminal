"""Builds app/static/data/latvia_results.json: the 15th Saeima election (3 October 2026), final results.

Everything comes from the Central Election Commission's own JSON (see app/services/latvia_client.py): national and
per-constituency party results from latest.json, per-municipality results (and the voters-abroad row) from each
constituency's novadi.json, and each list's candidates (to name the elected members) from kandidati.json. Party abbreviations,
English names, leaders and 2022 seats come from Wikipedia's party overview table; each leader's photo is that person's article
image, saved under app/static/images/latvia_candidates/ (a leader with no article image gets the standard placeholder).

The build is checked before anything is written: the 14 lists must all match a Wikipedia row, the constituency and
municipality party votes must add up to the national totals, and the 100 seats must add up -- otherwise it aborts and the
previous file stays in place.

Usage: python -m ingestion.build_latvia_results
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.services import latvia_client as client
from app.services import vote_shares
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import article_texts, leader_photos  # noqa: F401 -- leader_photos reused for the photos
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "latvia_results.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "latvia_candidates"
ELECTION_DATE = "2026-10-03"
TOTAL_SEATS = 100
THRESHOLD_PCT = 5


def unit(n: dict) -> dict:
    return {"name": n["name"], "registeredVoters": n["registeredVoters"], "ballotsCast": n["ballotsCast"],
            "turnoutPct": n["turnoutPct"], "parties": client.party_votes(n["parties"])}


def main() -> None:
    latest = client.fetch_json("/latest.json")
    if latest["meta"].get("status") != "galigi" or latest["precincts"]["counted"] != latest["precincts"]["total"]:
        raise RuntimeError("the CVK count is not final yet; keeping the existing latvia_results.json")
    wikitext = fetch_wikitext(client.WIKIPEDIA_PAGE)
    if not wikitext:
        raise RuntimeError("could not fetch the Wikipedia party table")
    wiki = client.match_parties(latest["parties"], client.parse_overview(wikitext))

    seats_2022 = client.parse_2022_constituency_seats(fetch_wikitext(client.WIKIPEDIA_2022_PAGE) or "")
    if set(seats_2022) != set(client.CONSTITUENCIES):
        raise RuntimeError("could not read the 2022 seats by constituency from Wikipedia")
    photos = leader_photos({w.person_title: w.person for w in wiki.values() if w.person_title},
                           photo_dir=PHOTO_DIR, url_prefix="/static/images/latvia_candidates")
    parties = []
    for p in sorted(latest["parties"], key=lambda p: -p["votes"]):
        w = wiki[p["listNumber"]]
        parties.append({
            "listNumber": p["listNumber"], "abbr": w.abbr, "name": w.name, "latvianName": w.latvian_name, "color": p["color"],
            "leader": w.person, "photo": photos.get(w.person_title) if w.person_title else None,
            "votes": p["votes"], "pct": p["percentage"], "seats": p["seats"], "seats2022": w.seats_2022,
        })

    constituencies, municipalities, abroad = {}, {}, None
    for cid in client.CONSTITUENCIES:
        d = next(d for d in latest["districts"] if d["id"] == cid)
        seats_by_list = {p["listNumber"]: p["seats"] for p in d["parties"]}
        elected = client.elected_candidates(client.fetch_json(f"/apgabali/{cid}/kandidati.json"), seats_by_list)
        entry = {"name": d["name"].replace("s apgabals", "").replace(" apgabals", ""), "seats": d["seats"],
                 "registeredVoters": d["registeredVoters"], "ballotsCast": d["ballotsCast"], "turnoutPct": d["turnoutPct"],
                 "validBallots": d["validBallots"], "precincts": d["precincts"]["total"], "parties": []}
        for p in sorted(d["parties"], key=lambda p: -p["votes"]):
            abbr = wiki[p["listNumber"]].abbr
            entry["parties"].append({"listNumber": p["listNumber"], "votes": p["votes"], "pct": p["percentage"], "seats": p["seats"],
                                     "seats2022": seats_2022[cid].get(abbr, 0), "elected": elected.get(p["listNumber"], [])})
        constituencies[cid] = entry
        for n in client.fetch_json(f"/apgabali/{cid}/novadi.json")["novadi"]:
            if n["unitCode"] == client.ABROAD_UNIT_CODE:
                abroad = unit(n)
            else:
                municipalities[n["unitCode"]] = {**unit(n), "constituency": cid}

    # Consistency checks: a mismatch means the CVK files disagree with each other, so nothing is written.
    assert sum(p["seats"] for p in parties) == TOTAL_SEATS, "party seats do not add up to 100"
    assert sum(c["seats"] for c in constituencies.values()) == TOTAL_SEATS
    assert abroad is not None, "no voters-abroad row"
    for p in parties:
        total = sum(q["votes"] for c in constituencies.values() for q in c["parties"] if q["listNumber"] == p["listNumber"])
        assert total == p["votes"], f"{p['abbr']}: constituency votes {total} != national {p['votes']}"
        assert sum(q["seats"] for c in constituencies.values() for q in c["parties"] if q["listNumber"] == p["listNumber"]) == p["seats"]
    for cid, c in constituencies.items():
        for p in c["parties"]:
            members = [m for m in municipalities.values() if m["constituency"] == cid]
            votes = sum(q["votes"] for m in members + ([abroad] if cid == "riga" else []) for q in m["parties"] if q["listNumber"] == p["listNumber"])
            assert votes == p["votes"], f"{cid} list {p['listNumber']}: municipality votes {votes} != constituency {p['votes']}"

    # Shares of the votes for the lists (the CVK's own percentages also count spoilt ballots, so they stop short of 100).
    for unit_rows in [parties, abroad["parties"], *(c["parties"] for c in constituencies.values()), *(m["parties"] for m in municipalities.values())]:
        vote_shares.restate_rows(unit_rows)

    atomic_write_json(OUT, {
        "election": {"date": ELECTION_DATE, "seats": TOTAL_SEATS, "thresholdPct": THRESHOLD_PCT, "status": "final",
                     "sourceUrl": client.SOURCE_URL, "partiesSourceUrl": client.WIKIPEDIA_URL,
                     "generatedAt": latest["meta"]["generatedAt"], "builtAt": datetime.now(timezone.utc).isoformat(timespec="seconds")},
        "turnout": latest["turnout"], "precincts": latest["precincts"],
        "parties": parties, "constituencies": constituencies, "municipalities": municipalities, "abroad": abroad,
    })
    print(f"Wrote latvia_results.json: {len(parties)} lists, {len(constituencies)} constituencies, {len(municipalities)} municipalities, "
          f"{sum(1 for p in parties if p['photo'])} leader photos")


if __name__ == "__main__":
    main()
