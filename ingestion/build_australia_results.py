"""Builds app/static/data/australia_election_results.json from the AEC's Tally
Room downloads (see app/services/australia_client.py) for one federal election.

Default: the 2025 federal election (event 31496), final results, May 3, 2025.
Shown as a historical election -- never as a live 2026 one.

What is built, and the denominators used:
  * per division: every candidate's first-preference votes and share of formal
    votes, the two-candidate-preferred (TCP) pair the AEC counted (kept as TCP --
    it is Labor vs Liberal/National only when the final two were those parties),
    the AEC's two-party-preferred (TPP) figures where published, formal and
    informal ballots, enrolment and turnout (of enrolment), the elected
    candidate (the AEC's own Elected flag -- never the largest first-preference
    count), and whether the seat changed hands.
  * per state/territory: House seats by party, TPP, enrolment, turnout, and the
    Senate result (first preferences by ticket, senators elected at this
    election, formal/informal ballots).
  * national: House seats by party and first-preference totals by party.
The Senate numbers are for the seats filled at this election only (40 of 76);
the continuing senators are not part of this data and no chamber total is made up.

Validation (the build stops rather than publish): every file must be the same
event and phase; 150 divisions; exactly one elected candidate per division;
division first-preference totals must equal the AEC's formal votes; party seat
counts must sum to 150.

Usage: python -m ingestion.build_australia_results [event_id]
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from app.services import australia_client as aec
from app.services import vote_shares
from ingestion import australia_parties as parties
from ingestion.atomic_write import atomic_write_json

DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT = DATA_DIR / "australia_election_results.json"
DEFAULT_EVENT = "31496"
ELECTION = {
    "31496": {"name": "2025 Australian federal election", "date": "2025-05-03", "year": 2025},
}
# The AEC's House downloads page notes: "TPP data for the division of Bradfield has been
# mathematically approximated" (its two final candidates were Liberal and an independent).
TPP_APPROXIMATED = {"Bradfield"}
HOUSE_SEATS = 150
SENATE_SEATS_AT_ELECTION = 40  # a half-Senate election: 6 per state, 2 per territory


def _pct(votes: int, total: int) -> float | None:
    return round(votes / total * 100, 2) if total else None


def build(event_id: str = DEFAULT_EVENT) -> dict:
    meta = ELECTION[event_id]
    tables = {}
    for name in (
        aec.HOUSE_FIRST_PREFS, aec.HOUSE_TCP, aec.HOUSE_TPP_BY_DIVISION, aec.HOUSE_TPP_BY_STATE, aec.HOUSE_CHANGED_HANDS,
        aec.ENROLMENT_BY_DIVISION, aec.TURNOUT_BY_DIVISION, aec.INFORMAL_BY_DIVISION, aec.SENATE_SENATORS,
        aec.SENATE_GROUPS_BY_STATE, aec.SENATE_TURNOUT_BY_STATE, aec.SENATE_INFORMAL_BY_STATE, aec.ENROLMENT_BY_STATE,
    ):
        tables[name] = aec.fetch_table(event_id, name)
    phases = {t.phase for t in tables.values()}
    if len(phases) != 1:
        raise SystemExit(f"files are from different phases: {phases}")
    phase = phases.pop()
    return assemble(tables, event_id, phase, meta)


def assemble(tables: dict, event_id: str, phase: str, meta: dict) -> dict:
    first = aec.parse_candidate_rows(tables[aec.HOUSE_FIRST_PREFS])
    tcp = aec.parse_candidate_rows(tables[aec.HOUSE_TCP])
    tpp = aec.parse_tpp_by_division(tables[aec.HOUSE_TPP_BY_DIVISION])
    tpp_state = aec.parse_tpp_by_state(tables[aec.HOUSE_TPP_BY_STATE])
    changed = aec.parse_changed_hands(tables[aec.HOUSE_CHANGED_HANDS])
    enrolment = aec.parse_enrolment(tables[aec.ENROLMENT_BY_DIVISION])
    turnout = aec.parse_turnout(tables[aec.TURNOUT_BY_DIVISION])
    informal = aec.parse_informal(tables[aec.INFORMAL_BY_DIVISION])

    # party identity: one abbreviation, one name (the AEC lists state-branch variants)
    name_votes: dict[str, Counter] = defaultdict(Counter)
    for c in first:
        if not c.informal:
            name_votes[c.party_ab][c.party_name] += c.votes
    party_names = {ab: parties.NAMES.get(ab) or (cnt.most_common(1)[0][0] or "No affiliation") for ab, cnt in name_votes.items()}

    divisions: dict[str, dict] = {}
    for c in first:
        d = divisions.setdefault(c.division_id, {"id": c.division_id, "name": c.division, "state": c.state, "candidates": []})
        if c.informal:
            continue
        d["candidates"].append({
            "id": c.candidate_id, "name": c.name, "partyAb": c.party_ab or "IND-NONE",
            "party": party_names.get(c.party_ab, "No affiliation"), "ballot": c.ballot_position,
            "votes": c.votes, "swing": c.swing, "elected": c.elected,
        })
    if len(divisions) != HOUSE_SEATS:
        raise SystemExit(f"expected {HOUSE_SEATS} divisions, found {len(divisions)}")

    tcp_by_div: dict[str, list] = defaultdict(list)
    for c in tcp:
        tcp_by_div[c.division_id].append(c)

    for div_id, d in divisions.items():
        cands = d["candidates"]
        formal_sum = sum(c["votes"] for c in cands)
        inf = informal.get(div_id)
        if inf and inf["formal"] != formal_sum:
            raise SystemExit(f"{d['name']}: candidate votes {formal_sum} != AEC formal votes {inf['formal']}")
        elected = [c for c in cands if c["elected"]]
        if len(elected) != 1:
            raise SystemExit(f"{d['name']}: {len(elected)} elected candidates")
        for c in cands:
            c["pct"] = _pct(c["votes"], formal_sum)
        cands.sort(key=lambda c: -c["votes"])
        win = elected[0]
        pair = sorted(tcp_by_div[div_id], key=lambda c: -c.votes)
        tcp_total = sum(c.votes for c in pair)
        d["tcp"] = {
            "total": tcp_total,
            "candidates": [{"id": c.candidate_id, "name": c.name, "partyAb": c.party_ab or "IND-NONE", "party": party_names.get(c.party_ab, "No affiliation"),
                            "votes": c.votes, "pct": _pct(c.votes, tcp_total), "swing": c.swing, "elected": c.elected} for c in pair],
        }
        if len(pair) != 2:
            raise SystemExit(f"{d['name']}: {len(pair)} TCP candidates")
        d["decidedOn"] = "first preferences" if win["id"] == cands[0]["id"] and cands[0]["pct"] and cands[0]["pct"] > 50 else "preferences"
        d["tpp"] = tpp.get(div_id)
        if d["tpp"] and d["name"] in TPP_APPROXIMATED:
            d["tpp"]["approximated"] = True
        d["winner"] = {"id": win["id"], "name": win["name"], "partyAb": win["partyAb"], "party": win["party"]}
        d["formal"] = formal_sum
        d["informal"] = inf["informal"] if inf else None
        d["informalPct"] = inf["informalPct"] if inf else None
        d["enrolment"] = enrolment.get(div_id)
        d["turnout"] = (turnout.get(div_id) or {}).get("turnout")
        d["turnoutPct"] = (turnout.get(div_id) or {}).get("turnoutPct")
        ch = changed.get(div_id)
        d["changedHands"] = ch["previousPartyAb"] if ch else None
        d["previousParty"] = ch["previousParty"] if ch else None

    # seats by party (the elected candidate's party abbreviation)
    def seats_for(divs):
        c = Counter(d["winner"]["partyAb"] for d in divs)
        return dict(c.most_common())

    all_divs = list(divisions.values())
    national_seats = seats_for(all_divs)
    if sum(national_seats.values()) != HOUSE_SEATS:
        raise SystemExit("party seats do not sum to 150")

    def first_prefs_for(divs):
        votes: Counter = Counter()
        for d in divs:
            for c in d["candidates"]:
                votes[c["partyAb"]] += c["votes"]
        stated = vote_shares.shares(votes)
        return [{"partyAb": ab, "votes": v, "pct": stated[ab]} for ab, v in votes.most_common()], sum(votes.values())

    nat_fp, nat_formal = first_prefs_for(all_divs)
    for row in nat_fp:
        row["seats"] = national_seats.get(row["partyAb"], 0)

    senators = aec.parse_senators(tables[aec.SENATE_SENATORS])
    if len(senators) != SENATE_SEATS_AT_ELECTION:
        raise SystemExit(f"expected {SENATE_SEATS_AT_ELECTION} senators elected, found {len(senators)}")
    groups = aec.parse_senate_groups(tables[aec.SENATE_GROUPS_BY_STATE])
    sen_turnout = aec.parse_turnout(tables[aec.SENATE_TURNOUT_BY_STATE], "StateAb")
    sen_informal = aec.parse_informal(tables[aec.SENATE_INFORMAL_BY_STATE], "StateAb")
    state_enrol = aec.parse_enrolment(tables[aec.ENROLMENT_BY_STATE], "StateAb")

    states = {}
    for st in aec.STATES:
        sdivs = [d for d in all_divs if d["state"] == st]
        fp, formal = first_prefs_for(sdivs)
        seats = seats_for(sdivs)
        for row in fp:
            row["seats"] = seats.get(row["partyAb"], 0)
        elected = sorted([s for s in senators if s["state"] == st], key=lambda s: s["order"] or 0)
        states[st] = {
            "name": aec.STATE_NAMES[st],
            "houseSeats": len(sdivs),
            "seats": seats,
            "firstPrefs": fp,
            "formal": formal,
            "tpp": tpp_state.get(st),
            "senate": {
                "seatsElected": len(elected),
                "senators": elected,
                "groups": sorted(groups.get(st, []), key=lambda g: -g["votes"]),
                "enrolment": state_enrol.get(st),
                "turnout": (sen_turnout.get(st) or {}).get("turnout"),
                "turnoutPct": (sen_turnout.get(st) or {}).get("turnoutPct"),
                "formal": (sen_informal.get(st) or {}).get("formal"),
                "informal": (sen_informal.get(st) or {}).get("informal"),
                "informalPct": (sen_informal.get(st) or {}).get("informalPct"),
            },
        }

    party_info = {}
    for ab in {c["partyAb"] for d in all_divs for c in d["candidates"]} | {s["partyAb"] for s in senators}:
        senator_party = next((s["party"] for s in senators if s["partyAb"] == ab), None)
        party_info[ab] = {"name": party_names.get(ab) or senator_party or ("No affiliation" if ab == "IND-NONE" else ab), "color": parties.color(ab)}
    party_info["IND-NONE"] = {"name": "No affiliation", "color": parties.COLORS["IND"]}

    national_tpp = _national_tpp(tpp_state)
    stamp = tables[aec.HOUSE_FIRST_PREFS].generated
    return {
        "election": {
            "name": meta["name"], "date": meta["date"], "year": meta["year"], "eventId": event_id,
            "phase": phase, "final": phase == "FinalResults", "aecGenerated": stamp,
            "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "houseSeats": HOUSE_SEATS, "majoritySeats": HOUSE_SEATS // 2 + 1,
            "senateSeatsElected": SENATE_SEATS_AT_ELECTION,
            "source": f"{aec.BASE}/{event_id}/Website/HouseDownloadsMenu-{event_id}-Csv.htm",
            "senateSource": f"{aec.BASE}/{event_id}/Website/SenateDownloadsMenu-{event_id}-Csv.htm",
        },
        "parties": party_info,
        "national": {"seats": national_seats, "firstPrefs": nat_fp, "formal": nat_formal, "tpp": national_tpp,
                     "informal": sum(d["informal"] or 0 for d in all_divs),
                     "enrolment": sum(d["enrolment"] or 0 for d in all_divs),
                     "turnout": sum(d["turnout"] or 0 for d in all_divs)},
        "states": states,
        "divisions": {d["id"]: d for d in sorted(all_divs, key=lambda d: int(d["id"]))},
    }


def _national_tpp(tpp_state: dict) -> dict:
    alp = sum(v["alpVotes"] or 0 for v in tpp_state.values())
    coal = sum(v["coalitionVotes"] or 0 for v in tpp_state.values())
    total = alp + coal
    return {"alpVotes": alp, "coalitionVotes": coal, "total": total, "alpPct": _pct(alp, total), "coalitionPct": _pct(coal, total)}


def main(event_id: str = DEFAULT_EVENT) -> None:
    data = build(event_id)
    atomic_write_json(OUT, data)
    print(f"wrote {OUT.name}: {len(data['divisions'])} divisions, seats {data['national']['seats']}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_EVENT)
