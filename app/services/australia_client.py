"""Client and pure parsers for the Australian Electoral Commission's (AEC) Tally
Room downloads, used for the 2025 federal election (event 31496, final results).

Source pages (read, not guessed):
  https://results.aec.gov.au/31496/Website/HouseDownloadsMenu-31496-Csv.htm
  https://results.aec.gov.au/31496/Website/SenateDownloadsMenu-31496-Csv.htm
Each link there is a CSV under /31496/Website/Downloads/<Name>Download-31496.csv.
The first line of every file is a banner ending in
"[Event:31496 Phase:FinalResults Generated:<timestamp> ...]"; the real header
follows on line 2. The same URLs serve a future federal election under that
event's own id, in the same format, so the parsers take the event id as data.

Nothing here decides what is displayed: the parsers return typed rows exactly as
the AEC publishes them (strings converted to numbers), and
ingestion/build_australia_results.py joins and validates them.
"""
from __future__ import annotations

import csv
import io
import re
import time
from dataclasses import dataclass

import requests

BASE = "https://results.aec.gov.au"
HEADERS = {"User-Agent": "TheElectionTerminal/1.0 (election results map)"}
REQUEST_PAUSE_SECONDS = 0.2
_BANNER = re.compile(r"\[Event:(?P<event>\d+) Phase:(?P<phase>\w+) Generated:(?P<generated>[\d:T-]+)")

# AEC download names (without the "Download-<event>.csv" suffix)
HOUSE_FIRST_PREFS = "HouseFirstPrefsByCandidateByVoteType"
HOUSE_TCP = "HouseTcpByCandidateByVoteType"
HOUSE_TPP_BY_DIVISION = "HouseTppByDivision"
HOUSE_TPP_BY_STATE = "HouseTppByState"
HOUSE_CHANGED_HANDS = "HouseSeatsWhichChangedHands"
ENROLMENT_BY_DIVISION = "GeneralEnrolmentByDivision"
TURNOUT_BY_DIVISION = "HouseTurnoutByDivision"
INFORMAL_BY_DIVISION = "HouseInformalByDivision"
SENATE_SENATORS = "SenateSenatorsElected"
SENATE_GROUPS_BY_STATE = "SenateFirstPrefsByStateByGroupByVoteType"
SENATE_TURNOUT_BY_STATE = "SenateTurnoutByState"
SENATE_INFORMAL_BY_STATE = "SenateInformalByState"
ENROLMENT_BY_STATE = "GeneralEnrolmentByState"
PARTIES = "GeneralPartyDetails"

STATES = ("NSW", "VIC", "QLD", "WA", "SA", "TAS", "ACT", "NT")
STATE_NAMES = {
    "NSW": "New South Wales", "VIC": "Victoria", "QLD": "Queensland", "WA": "Western Australia",
    "SA": "South Australia", "TAS": "Tasmania", "ACT": "Australian Capital Territory", "NT": "Northern Territory",
}


@dataclass
class Table:
    event: str
    phase: str
    generated: str
    rows: list[dict]


def download_url(event_id: str | int, name: str) -> str:
    return f"{BASE}/{event_id}/Website/Downloads/{name}Download-{event_id}.csv"


def parse_table(text: str) -> Table:
    """One AEC CSV: banner line, then a normal header and rows."""
    text = text.lstrip("﻿")
    banner, _, body = text.partition("\n")
    m = _BANNER.search(banner)
    if not m:
        raise ValueError(f"not an AEC download (no event banner): {banner[:80]!r}")
    rows = list(csv.DictReader(io.StringIO(body)))
    return Table(m["event"], m["phase"], m["generated"], rows)


def fetch_table(event_id: str | int, name: str, session: requests.Session | None = None) -> Table:
    http = session or requests
    response = http.get(download_url(event_id, name), headers=HEADERS, timeout=60)
    response.raise_for_status()
    time.sleep(REQUEST_PAUSE_SECONDS)
    table = parse_table(response.content.decode("utf-8-sig"))
    if table.event != str(event_id):
        raise ValueError(f"{name}: asked for event {event_id}, file is event {table.event}")
    return table


def _surname(surname: str) -> str:
    """The AEC writes surnames in capitals ("O'BRIEN", "McCALLUM"); show them as names."""
    out = []
    for token in re.split(r"(\s+)", surname.strip()):
        if token.isupper():
            out.append(token.title())
        elif re.fullmatch(r"Mc[A-Z]+", token):
            out.append("Mc" + token[2:].title())
        else:
            out.append(token)
    return "".join(out)


def _int(value: str | None) -> int | None:
    value = (value or "").strip().replace(",", "")
    return int(value) if value else None


def _float(value: str | None) -> float | None:
    value = (value or "").strip()
    return float(value) if value else None


# ---- House of Representatives ----

@dataclass
class CandidateResult:
    division_id: str
    division: str
    state: str
    candidate_id: str
    name: str
    party_ab: str
    party_name: str
    ballot_position: int
    elected: bool
    votes: int
    swing: float | None
    informal: bool


def parse_candidate_rows(table: Table) -> list[CandidateResult]:
    """First-preference or two-candidate-preferred rows (same layout). The
    pseudo-candidate "Informal" (id 999) is flagged, never treated as a candidate."""
    out = []
    for r in table.rows:
        surname = r["Surname"].strip()
        given = r["GivenNm"].strip()
        out.append(CandidateResult(
            division_id=r["DivisionID"].strip(),
            division=r["DivisionNm"].strip(),
            state=r["StateAb"].strip(),
            candidate_id=r["CandidateID"].strip(),
            name=f"{given} {_surname(surname)}".strip(),
            party_ab=r["PartyAb"].strip(),
            party_name=r["PartyNm"].strip(),
            ballot_position=_int(r["BallotPosition"]) or 0,
            elected=r["Elected"].strip().upper() == "Y",
            votes=_int(r["TotalVotes"]) or 0,
            swing=_float(r.get("Swing")),
            informal=r["CandidateID"].strip() == "999" or r["PartyNm"].strip() == "Informal",
        ))
    return out


def parse_tpp_by_division(table: Table) -> dict[str, dict]:
    """Two-party-preferred (Labor vs Liberal/National Coalition), by division id."""
    out = {}
    for r in table.rows:
        out[r["DivisionID"].strip()] = {
            "alpVotes": _int(r["Australian Labor Party Votes"]),
            "alpPct": _float(r["Australian Labor Party Percentage"]),
            "coalitionVotes": _int(r["Liberal/National Coalition Votes"]),
            "coalitionPct": _float(r["Liberal/National Coalition Percentage"]),
            "total": _int(r["TotalVotes"]),
            "swing": _float(r["Swing"]),
        }
    return out


def parse_tpp_by_state(table: Table) -> dict[str, dict]:
    out = {}
    for r in table.rows:
        out[r["StateAb"].strip()] = {
            "alpVotes": _int(r["Australian Labor Party Votes"]),
            "alpPct": _float(r["Australian Labor Party Percentage"]),
            "coalitionVotes": _int(r["Liberal/National Coalition Votes"]),
            "coalitionPct": _float(r["Liberal/National Coalition Percentage"]),
            "total": _int(r["TotalVotes"]),
            "swing": _float(r["Swing"]),
        }
    return out


def parse_enrolment(table: Table, key: str = "DivisionID") -> dict[str, int]:
    return {r[key].strip(): _int(r["Enrolment"]) for r in table.rows}


def parse_turnout(table: Table, key: str = "DivisionID") -> dict[str, dict]:
    return {
        r[key].strip(): {"turnout": _int(r["Turnout"]), "turnoutPct": _float(r["TurnoutPercentage"]), "swing": _float(r["TurnoutSwing"])}
        for r in table.rows
    }


def parse_informal(table: Table, key: str = "DivisionID") -> dict[str, dict]:
    return {
        r[key].strip(): {"formal": _int(r["FormalVotes"]), "informal": _int(r["InformalVotes"]), "informalPct": _float(r["InformalPercent"]), "swing": _float(r["InformalSwing"])}
        for r in table.rows
    }


def parse_changed_hands(table: Table) -> dict[str, dict]:
    return {
        r["DivisionID"].strip(): {"previousPartyAb": r["PreviousPartyAb"].strip(), "previousParty": r["PreviousPartyNm"].strip()}
        for r in table.rows
    }


# ---- Senate ----

def parse_senators(table: Table) -> list[dict]:
    return [
        {
            "state": r["StateAb"].strip(),
            "name": f"{r['GivenNm'].strip()} {_surname(r['Surname'])}".strip(),
            "partyAb": r["PartyAb"].strip(),
            "party": r["PartyNm"].strip(),
            "order": _int(r["ElectedOrder"]),
        }
        for r in table.rows
    ]


def parse_senate_groups(table: Table) -> dict[str, list[dict]]:
    """First preferences by state and ballot group (a party's ticket)."""
    out: dict[str, list[dict]] = {}
    for r in table.rows:
        out.setdefault(r["StateAb"].strip(), []).append({
            "groupAb": r["GroupAb"].strip(),
            "group": r["GroupNm"].strip(),
            "votes": _int(r["TotalVotes"]) or 0,
            "pct": _float(r["TotalPercentage"]),
        })
    return out
