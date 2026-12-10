"""Writes ingestion/election_backgrounds/us_primaries_calendar.json: Background notes for the U.S. primaries that have no hand-written one -- 2026 statewide offices and state
legislatures, every 2028 primary with a race held here, and the 2027 and 2028 primaries for statewide offices other than governor (lieutenant governor, attorney general,
secretary of state, treasurer, auditor and the rest), and the 2027 and 2028 state legislative primaries.

Each sentence is a fact already held: dates, runoffs, parties and candidate names from the election database, how a state's primary works from its state_primary_types row (nothing is
said where there is none), and 2028 dates and systems from ingestion/primary_dates_2028.csv with that row's own source. No result is reported and no issue is inferred. The Senate,
governor and House primaries of 2026, the 2027 primaries and the national notes are hand-written in the other us_primaries_*.json files.

The notes are a snapshot: re-run after primary dates or candidate lists change, then build.

Usage:
  python -m ingestion.draft_primary_backgrounds --as-of YYYY-MM-DD
  python -m ingestion.build_election_backgrounds
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "election.db"
DATES_2028 = Path(__file__).resolve().parent / "primary_dates_2028.csv"
OUT_PATH = Path(__file__).resolve().parent / "election_backgrounds" / "us_primaries_calendar.json"
BASIS = "The election database: its primary races, dates and candidate lists"

OFFICES = {"ATTORNEY_GENERAL": "attorney general", "SECRETARY_OF_STATE": "secretary of state", "LIEUTENANT_GOVERNOR": "lieutenant governor", "OTHER_STATEWIDE": "other statewide office"}
LEGISLATURE = ("STATE_HOUSE", "STATE_LEG_LOWER", "STATE_LEG_UPPER")
PARTIES = {"DEM": "Democratic", "REP": "Republican"}
SYSTEMS = {
    "OPEN": "Primaries here are open: no party membership is needed to choose a party's ballot.",
    "CLOSED": "Primaries here are closed: only voters registered with a party vote in its contest.",
    "SEMI_CLOSED": "Unaffiliated voters may take part in a party's primary; registered members vote in their own.",
}
STATE_SYSTEMS = {                               # where a state's own row says something the general sentence would miss
    "AK": "Candidates of every party share one ballot, and the top four advance.",
    "CA": "Candidates of every party share one ballot, and the top two advance.",
    "WA": "Candidates of every party share one ballot, and the top two advance.",
    "AZ": "Unaffiliated voters may choose either party's ballot; party members vote their own.",
    "IA": "Primaries here are closed, though voters may register or change party at the polls.",
    "NJ": "Primaries here are closed, though unaffiliated voters may declare a party at the polls.",
    "KS": "Unaffiliated voters may join a party at the polls on primary day to vote in its contest.",
    "OH": "No party registration is required, but a voter must ask for one party's ballot.",
}
SYSTEMS_2028 = {"TOP_TWO": " Candidates of every party will share one ballot, and the top two advance.",
                "TOP_FOUR": " Candidates of every party will share one ballot, and the top four advance."}
SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}


def spoken(day: str) -> str:
    when = date.fromisoformat(day[:10])
    return f"{when.day} {when.strftime('%B')}"


def listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def surname(name: str) -> str:
    words = [w for w in re.sub(r"\(.*?\)", "", name).replace(",", " ").split() if w.lower() not in SUFFIXES]
    return words[-1].lower() if words else name.lower()


def candidates(con: sqlite3.Connection, race_id: int) -> list[tuple[str, bool]]:
    """(name, incumbent) of a race, the most-voted four first in line, one per surname (sources spell some people twice)."""
    votes = dict(con.execute("select candidate_id, max(votes) from result_snapshots where race_id=? and county_fips is null group by candidate_id", (race_id,)))
    rows = con.execute("select id, name, incumbent from candidates where race_id=? and coalesce(withdrawn, 0)=0", (race_id,)).fetchall()
    seen, people = set(), []
    for cid, name, incumbent in sorted(rows, key=lambda r: (not r[2], -(votes.get(r[0]) or 0), r[1])):
        if re.search(r"write-?in|uncommitted|scatter|eliminated|none of", name, re.I) or surname(name) in seen:
            continue
        seen.add(surname(name))
        people.append((name.strip(), bool(incumbent)))
    return people


PLURALS = {"DEM": "Democrats", "REP": "Republicans"}


def field(con: sqlite3.Connection, race_id: int, party: str | None) -> str:
    """One side of a primary, in a sentence: who stood, the incumbent named as one."""
    people = candidates(con, race_id)
    if not people or (party and party not in PARTIES):
        return ""
    shown = sorted(people[:4], key=lambda p: (not p[1], surname(p[0])))
    names = [f"incumbent {name}" if incumbent else name for name, incumbent in shown]
    if len(people) == 1:
        return f"{names[0][0].upper()}{names[0][1:]} was the only {PARTIES[party]} candidate." if party else f"{names[0][0].upper()}{names[0][1:]} was the only candidate."
    among = listed(names) if len(people) <= 4 else ", ".join(names) + " and others"
    return f"{PLURALS[party]} chose among {among}." if party else f"Candidates of all parties shared one ballot, among them {listed(names)}."


# The standfirst names the primary's rules only where they change what the ballot looks like (owner, 2026-12-07: short, NBC-style notes).
SHARED_BALLOT = ("AK", "CA", "WA")


def system_sentence(con: sqlite3.Connection, abbr: str) -> str:
    row = con.execute("select p.primary_type from state_primary_types p join states s on s.fips=p.state_fips where s.abbr=?", (abbr,)).fetchone()
    return (STATE_SYSTEMS.get(abbr) or SYSTEMS.get(row[0], "")) if row else ""


def fitted(sentences: list[str], limit: int = 420) -> str:
    """The sentences in order, leaving off whole ones that no longer fit."""
    out = ""
    for sentence in (s for s in sentences if s):
        if len(out) + len(sentence) + 1 <= limit:
            out = f"{out} {sentence}".strip()
    return out


def races(con: sqlite3.Connection, year: int) -> dict:
    """(state abbr, state name, office type) -> its primary races of one year."""
    grouped = defaultdict(list)
    rows = con.execute("select s.abbr, s.name, o.type, r.id, r.election_date, r.party, coalesce(r.is_runoff, 0), o.title from races r join offices o on o.id=r.office_id "
                       "join states s on s.fips=o.state_fips where r.election_type='PRIMARY' and substr(r.election_date, 1, 4)=? order by r.election_date, r.party, r.id", (str(year),))
    for abbr, state, office, rid, day, party, runoff, title in rows:
        grouped[(abbr, state, office)].append({"id": rid, "day": day[:10], "party": party, "runoff": bool(runoff), "title": title or ""})
    return grouped


def when_sentence(subject: str, held: list[dict]) -> str:
    first = sorted({r["day"] for r in held if not r["runoff"]}) or sorted({r["day"] for r in held})
    text = f"{subject} on {listed([spoken(d) for d in first])}"
    runoffs = sorted({r["day"] for r in held if r["runoff"]} - set(first))
    if runoffs:
        text += f", with {'a runoff' if len(runoffs) == 1 else 'runoffs'} on {listed([spoken(d) for d in runoffs])}"
    return text + "."


def notes_2026(con: sqlite3.Connection) -> dict:
    entries, legislature = {}, defaultdict(list)
    for (abbr, state, office), held in sorted(races(con, 2026).items()):
        if office in LEGISLATURE:
            legislature[(abbr, state)] += [dict(r, office=office) for r in held]
        if office not in OFFICES:
            continue
        first_round = [r for r in held if not r["runoff"]]
        if office == "OTHER_STATEWIDE":
            posts = sorted({r["title"].removeprefix(state).strip() or r["title"] for r in held})
            sentences = [when_sentence(f"{state} chose nominees for other statewide offices", held)]
            if len(posts) == 1:
                sentences.append(f"The office on the ballot was {posts[0]}.")
                sentences += [field(con, r["id"], r["party"]) for r in sorted(first_round, key=lambda r: (r["party"] or "", r["day"]))]
            else:
                sentences.append(f"The offices were {listed(posts)}.")
                people = sorted({name for r in first_round for name, incumbent in candidates(con, r["id"]) if incumbent}, key=surname)
                if people:
                    sentences.append(f"Incumbents on the ballot included {listed(people[:4])}.")
        else:
            sentences = [when_sentence(f"{state} held its {OFFICES[office]} primary", held)]
            sentences += [field(con, r["id"], r["party"]) for r in sorted(first_round, key=lambda r: (r["party"] or "", r["day"]))]
            if abbr in SHARED_BALLOT:
                sentences.append(system_sentence(con, abbr))
        label = "other statewide office primaries" if office == "OTHER_STATEWIDE" else f"{OFFICES[office]} primary"
        entries[f"US-2026-{office}_PRIMARY-{abbr}"] = {"title": f"{state}: 2026 {label}", "summary": fitted(sentences), "basis": BASIS}
    for (abbr, state), held in sorted(legislature.items()):
        chambers = {r["office"] for r in held}
        if abbr == "NE":
            seats, system = "the one-house Legislature", "The Legislature is nonpartisan, so its candidates share one primary ballot."
        else:
            seats = "both chambers" if {"STATE_LEG_UPPER"} < chambers else "the upper chamber" if chambers == {"STATE_LEG_UPPER"} else "the lower chamber"
            system = system_sentence(con, abbr) if abbr in SHARED_BALLOT else ""
        sentences = [when_sentence(f"{state} picked its nominees for {seats}", held), system, "Open a district to see its own contest."]
        entries[f"US-2026-STATE_LEGISLATURE_PRIMARY-{abbr}"] = {"title": f"{state}: 2026 legislative primaries", "summary": fitted(sentences), "basis": BASIS}
    return entries


def statewide_post(office: str, held: list[dict], state: str) -> tuple[str, str]:
    """(the label of a statewide office's note, the office as a sentence names it); several OTHER_STATEWIDE offices are named by their titles."""
    if office != "OTHER_STATEWIDE":
        return OFFICES[office], OFFICES[office]
    posts = sorted({r["title"].removeprefix(state).strip() or r["title"] for r in held})
    return "other statewide office", listed(posts)


def notes_2027(con: sqlite3.Connection) -> dict:
    """The 2027 primaries for statewide offices other than governor (Kentucky and Mississippi; Louisiana's open ballot is its general election and has none)."""
    entries = {}
    for (abbr, state, office), held in sorted(races(con, 2027).items()):
        if office not in OFFICES:
            continue
        label, race = statewide_post(office, held, state)
        first = sorted({r["day"] for r in held if not r["runoff"]})
        when = date.fromisoformat(first[0])
        summary = (f"{state} is set to pick its 2027 nominees for {race} on {when.day} {when.strftime('%B %Y')}. The field is still forming, with candidates listed as they declare.")
        entries[f"US-2027-{office}_PRIMARY-{abbr}"] = {"title": f"{state}: 2027 {label} primary", "summary": summary, "basis": BASIS}
    return {**entries, **legislature_notes(con, 2027)}


def legislature_notes(con: sqlite3.Connection, year: int) -> dict:
    """One note per state with legislative primaries in a later cycle: the day they are set for."""
    held_by_state = defaultdict(list)
    for (abbr, state, office), held in sorted(races(con, year).items()):
        if office in LEGISLATURE:
            held_by_state[(abbr, state)] += held
    entries = {}
    for (abbr, state), held in sorted(held_by_state.items()):
        when = date.fromisoformat(min(r["day"] for r in held if not r["runoff"]))
        kind = "its nonpartisan legislative primary" if abbr == "NE" else "its legislative primaries"
        summary = (f"{state} is set to hold {kind} for {year} on {when.day} {when.strftime('%B %Y')}. "
                   "The field is still forming, with candidates listed as they declare. Open a district to see its own contest.")
        entries[f"US-{year}-STATE_LEGISLATURE_PRIMARY-{abbr}"] = {"title": f"{state}: {year} legislative primaries", "summary": summary, "basis": BASIS}
    return entries


def notes_2028(con: sqlite3.Connection) -> dict:
    with DATES_2028.open(encoding="utf-8", newline="") as handle:
        calendar = {row["state_abbr"]: row for row in csv.DictReader(handle)}
    offices = {"SENATE": ("U.S. Senate", "U.S. Senate"), "HOUSE": ("U.S. House", "U.S. House"), "GOVERNOR": ("governor", "governor")}
    entries = {}
    for (abbr, state, office), held in sorted(races(con, 2028).items()):
        if office in OFFICES and abbr in calendar:
            offices[office] = statewide_post(office, held, state)
        if office not in offices or abbr not in calendar:
            continue
        row = calendar[abbr]
        label, race = offices[office]
        place = state
        if abbr == "DC":
            place, race = "the District of Columbia", "its U.S. House delegate" if office == "HOUSE" else race
        when = date.fromisoformat(row["election_date"])
        chooser = place[0].upper() + place[1:]
        summary = (f"{chooser} is set to pick its 2028 nominees for {race} on {when.day} {when.strftime('%B %Y')}." + SYSTEMS_2028.get(row["system"], "")
                   + " The field is still forming, with candidates listed as they declare.")
        entries[f"US-2028-{office}_PRIMARY-{abbr}"] = {"title": f"{state}: 2028 {label} primary", "summary": summary,
                                                       "links": [["Primary date: state law or election calendar", row["source_url"]]], "asOf": row["checked"]}
    return {**entries, **legislature_notes(con, 2028)}


def draft(db_path: Path = DB_PATH) -> dict:
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        return {**notes_2026(con), **notes_2027(con), **notes_2028(con)}
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--as-of", required=True, help="the date the database was read, YYYY-MM-DD")
    args = parser.parse_args()
    entries = draft()
    lines = ",\n".join(f" {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in entries.items())
    OUT_PATH.write_text('{\n"asOf": "%s",\n"entries": {\n%s\n}\n}\n' % (date.fromisoformat(args.as_of).isoformat(), lines), encoding="utf-8", newline="\n")
    print(f"Wrote {OUT_PATH.name} ({len(entries)} notes)")


if __name__ == "__main__":
    main()
