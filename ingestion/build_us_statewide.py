"""Builds the 2027 and 2028 statewide executive elections other than governor (lieutenant governor, attorney general, secretary of state, treasurer, auditor, and the
other statewide offices a state's own election article lists):

  ingestion/races_candidates_2027_statewide.csv  -> python -m ingestion.load_races_candidates ingestion/races_candidates_2027_statewide.csv
  ingestion/races_candidates_2028_statewide.csv  -> python -m ingestion.load_races_candidates ingestion/races_candidates_2028_statewide.csv

Same pipeline, tables and shapes as the 2026 races and the 2027/2028 governor races: an Office per state and kind (the same Office row the 2026 race of that
seat uses -- one row carries every cycle), a Race per primary / general election, the declared people as candidates. The state view's "Other" menu lists
Lieutenant Governor, Attorney General and Secretary of State for any state that has such a race that year; treasurers, auditors and the rest are OTHER_STATEWIDE
rows with the office name in `office_title`, as in 2026.  Dates, poll-close times and nomination systems are the governor race's of the same state and year
(ingestion/build_us_2027_governor.py, ingestion/primary_dates_2028.csv, ingestion/election_calendar_20xx.csv), because the state votes on every office on one day.

Sources (English Wikipedia, fetched each time this is run; nothing about who holds an office or who is running is written in this file):
  Lists     "<year> United States lieutenant gubernatorial / attorney general / secretary of state / state treasurer / state auditor elections": the "Race summary"
            table's rows are the states that elect the office, each with its incumbent and the people it lists as running.
  2028 attorney general  There is no 2028 article yet. The attorneys general elected in 2024 (four-year terms; Vermont's two-year term comes up again) are the 2028
            seats, and "2028 United States elections" gives the count ("Ten states"), which this refuses to build without.  Nobody is listed as running: no source says.
  Other offices  (2027 only) the headings of the state's own "2027 <State> elections" article that name a statewide commissioner or superintendent; district-elected
            commissions (Public Service, Transportation) are not statewide and are left out.  Louisiana has no such article yet, so its other statewide offices
            (agriculture, insurance) are not built.
  Conventions  A state that nominates an office at a party convention instead of a primary has no primary race for it (Indiana's attorney general: the 2024 election's
            article records the June Republican and July Democratic conventions); its candidates stay on the general election.

Candidate portraits already approved for the same person in the same state are carried over with:  python -m ingestion.build_us_statewide --photos

Usage: python -m ingestion.build_us_statewide
"""
from __future__ import annotations

import csv
import re
import sys
from datetime import date
from pathlib import Path

from ingestion.build_us_2027_governor import STATES as STATES_2027
from ingestion.build_us_2028 import (WIKI, clean, declared, fetch, plain, primaries, race_rows, rows_of, same_person, section_text, sections, sortname,
                                     table_candidates)

ROOT = Path(__file__).resolve().parent.parent
HEADER = ["state_abbr", "office_type", "district", "election_type", "party", "election_date", "is_runoff", "candidate_name", "candidate_party",
          "incumbent", "withdrawn", "source_url", "is_special", "office_title"]
MAIN_PAGE = "2028 United States elections"
ATTORNEY_GENERAL_2024 = "2024 United States attorney general elections"

# kind -> (OfficeType, the words of the article's title, default office title for an OTHER_STATEWIDE office, keyword of an existing office of that kind)
KINDS = {
    "LIEUTENANT_GOVERNOR": ("LIEUTENANT_GOVERNOR", "lieutenant gubernatorial", None, None),
    "ATTORNEY_GENERAL": ("ATTORNEY_GENERAL", "attorney general", None, None),
    "SECRETARY_OF_STATE": ("SECRETARY_OF_STATE", "secretary of state", None, None),
    "STATE_TREASURER": ("OTHER_STATEWIDE", "state treasurer", "State Treasurer", "treasurer"),
    "STATE_AUDITOR": ("OTHER_STATEWIDE", "state auditor", "State Auditor", "auditor"),
}
# A statewide office elected by a party convention rather than a primary: (state, office type) -> the page that says so
CONVENTION = {("IN", "ATTORNEY_GENERAL"): WIKI + "2024_Indiana_Attorney_General_election"}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
# headings of a state article that name a statewide office besides the ones the national lists cover; district commissions are not statewide
EXTRA_OFFICE = re.compile(r"^(?:commissioner of (?:agriculture|insurance|labor|lands?|education)|superintendent of |(?:state )?(?:comptroller|controller)|tax commissioner)", re.I)


def article_title(year: int, kind: str) -> str:
    return f"{year} United States {KINDS[kind][1]} elections"


def summary_table(text: str) -> str:
    return section_text(text, "States") if any(t == "States" for _l, t, _b in sections(text)) else section_text(text, "Race summary")


def read_list(year: int, kind: str, states: dict[str, str], *, text: str | None = None) -> list[dict]:
    """One dict per state that elects the office: state, incumbent, candidates, source, title (None unless OTHER_STATEWIDE)."""
    title = article_title(year, kind)
    body = clean(text if text is not None else fetch(title))
    table = summary_table(body)
    out = []
    for row in rows_of(table):
        head = re.search(r"^!\s*\[\[([^\]|]*)\|([^\]]+)\]\]", row.strip(), re.M)
        if not head or head.group(2).strip() not in states:
            continue
        name = head.group(2).strip()
        linked = re.match(r"^\d{4} (.+?) election$", head.group(1).strip())
        default = KINDS[kind][2]
        office_title = (linked.group(1) if linked and linked.group(1).startswith(name) else f"{name} {default}") if default else None
        out.append({"state": states[name], "incumbent": sortname(row), "candidates": table_candidates(row), "source": WIKI + title.replace(" ", "_"),
                    "title": office_title, "kind": kind})
    return out


def attorneys_general_2028(states: dict[str, str], *, main: str | None = None, last: str | None = None) -> list[dict]:
    """The 2028 attorney general seats: the 2024 winners' states (the count must match the one "2028 United States elections" states)."""
    stated = re.search(r"(\w+) states will be holding Attorney general elections", main if main is not None else fetch(MAIN_PAGE), re.I)
    expected = NUMBER_WORDS.get(stated.group(1).lower()) if stated else None
    table = summary_table(clean(last if last is not None else fetch(ATTORNEY_GENERAL_2024)))
    out = []
    for row in rows_of(table):
        head = re.search(r"^!\s*\[\[([^\]|]*)\|([^\]]+)\]\]", row.strip(), re.M)
        if not head or head.group(2).strip() not in states:
            continue
        # no incumbent is named: the 2024 winner may have left office since (Missouri's did), and no source for 2028 says who holds each seat
        out.append({"state": states[head.group(2).strip()], "incumbent": None, "candidates": [],
                    "source": WIKI + MAIN_PAGE.replace(" ", "_"), "title": None, "kind": "ATTORNEY_GENERAL"})
    if expected is None or len(out) != expected:
        raise RuntimeError(f"2028 attorney general seats: {len(out)} read, the main article says {stated.group(0) if stated else 'nothing'}; keeping the existing files")
    return out


def extra_offices(year: int, abbr: str, name: str, *, text: str | None = None, pages=None) -> list[dict]:
    """Statewide offices the state's own article names beyond the national lists: title, incumbent, candidates (people under a 'Declared' heading)."""
    try:
        body = clean(text if text is not None else fetch(f"{year} {name} elections"))
    except RuntimeError:
        print(f"{abbr}: no {year} state article; its other statewide offices are not built")
        return []
    out = []
    for _level, heading, content in sections(body):
        label = re.sub(r"\s+", " ", plain(heading))
        if not EXTRA_OFFICE.match(label):
            continue
        content = section_text(body, heading.strip())          # with its sub-sections: the party and "Declared" headings are below the office's
        main = re.search(r"\{\{main\|([^}|]+)", content)
        people = declared(content)
        if not people and main:
            try:
                people = declared(pages(main.group(1).strip()) if pages else fetch(main.group(1).strip()))
            except RuntimeError:
                people = []
        found = re.search(r"Incumbent[^\[\n]*\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", content)
        source = WIKI + (main.group(1).strip() if main else f"{year} {name} elections").replace(" ", "_")
        out.append({"state": abbr, "incumbent": plain(found.group(2) or found.group(1)) if found else None, "candidates": people, "source": source,
                    "title": f"{name} {label}", "kind": "EXTRA"})
    return out


def resolve_titles(races: list[dict], existing: dict[str, list[str]]) -> None:
    """An OTHER_STATEWIDE seat takes the title its 2026 office already has when the state has exactly one office of that kind, so one Office row carries every cycle."""
    for race in races:
        if not race["title"]:
            continue
        keyword = KINDS[race["kind"]][3] if race["kind"] in KINDS else next((w for w in ("agricultur", "insurance", "labor", "land", "education", "superintendent", "comptroller", "controller", "tax")
                                                                              if w in race["title"].lower()), None)
        same = [t for t in existing.get(race["state"], []) if keyword and keyword in t.lower() and not re.search(r"court|judge|justice|retention", t, re.I)]
        if len(same) == 1:
            race["title"] = same[0]


def existing_titles() -> dict[str, list[str]]:
    from app.db import SessionLocal
    from app.models.election import Office, OfficeType, State

    db = SessionLocal()
    try:
        abbr = {s.fips: s.abbr for s in db.query(State).all()}
        out: dict[str, list[str]] = {}
        for office in db.query(Office).filter(Office.type == OfficeType.OTHER_STATEWIDE, Office.title.isnot(None)):
            out.setdefault(abbr[office.state_fips], []).append(office.title)
        return out
    finally:
        db.close()


def rows_2027(race: dict) -> list[list[str]]:
    cfg = STATES_2027.get(race["state"])
    if cfg is None:
        return []
    out = []
    office = KINDS[race["kind"]][0] if race["kind"] in KINDS else "OTHER_STATEWIDE"
    for election_type, party, day, runoff in cfg["races"]:
        # Kentucky and Mississippi build their primaries only (their November generals follow the nominees); Louisiana's open October ballot is its general election
        people = [p for p in race["candidates"] if (election_type == "PRIMARY" and p[1] == party) or (election_type == "GENERAL" and not runoff)]
        base = [race["state"], office, "", election_type, party, day, "true" if runoff else "false"]
        tail = [race["source"], "", race["title"] or ""]
        if not people:
            out.append(base + ["", "", "", ""] + tail)
        for name, candidate_party in people:
            out.append(base + [name, candidate_party, str(same_person(name, race["incumbent"])).lower(), "false"] + tail)
    return out


def rows_2028(race: dict, primary_days: dict[str, dict]) -> list[list[str]]:
    office = KINDS[race["kind"]][0] if race["kind"] in KINDS else "OTHER_STATEWIDE"
    primary = None if (race["state"], office) in CONVENTION else primary_days.get(race["state"])
    return [row + [race["title"] or ""] for row in race_rows(race, office, primary)]


def write(path: Path, rows: list[list[str]]) -> None:
    rows = sorted(rows, key=lambda r: (r[0], r[1], r[13], r[3], r[4], r[5], r[6], r[7]))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)


def build() -> None:
    from app.db import SessionLocal
    from app.models.election import State

    db = SessionLocal()
    try:
        states = {s.name: s.abbr for s in db.query(State).all() if int(s.fips) <= 56}
    finally:
        db.close()
    names = {abbr: name for name, abbr in states.items()}
    existing = existing_titles()

    seats_2027: list[dict] = []
    for kind in KINDS:
        seats_2027 += read_list(2027, kind, states)
    for abbr in STATES_2027:
        seats_2027 += extra_offices(2027, abbr, names[abbr])
    resolve_titles(seats_2027, existing)
    days = {abbr: row for abbr, row in primaries().items()}
    seats_2028: list[dict] = attorneys_general_2028(states)
    for kind in KINDS:
        if kind != "ATTORNEY_GENERAL":
            seats_2028 += read_list(2028, kind, states)
    resolve_titles(seats_2028, existing)

    rows_a = [row for seat in seats_2027 for row in rows_2027(seat)]
    rows_b = [row for seat in seats_2028 for row in rows_2028(seat, days)]
    if not rows_a or not rows_b:
        raise RuntimeError("nothing read; keeping the existing files")
    write(ROOT / "ingestion" / "races_candidates_2027_statewide.csv", rows_a)
    write(ROOT / "ingestion" / "races_candidates_2028_statewide.csv", rows_b)
    for year, seats in ((2027, seats_2027), (2028, seats_2028)):
        print(f"{year}: {len(seats)} seats")
        for seat in sorted(seats, key=lambda s: (s["state"], s["kind"])):
            print("  ", seat["state"], seat["title"] or seat["kind"], "| incumbent:", seat["incumbent"], "|", [f"{n} ({p})" for n, p in seat["candidates"]])


def attach_photos() -> None:
    """Gives each 2027 and 2028 statewide candidate the portrait the same person (same name, same state) already has on an earlier race. Never matches on name alone."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models.election import Candidate, Office, OfficeType, Race

    earlier = SessionLocal()
    known: dict[tuple[str, str], str] = {}
    for name, state, photo in earlier.execute(select(Candidate.name, Office.state_fips, Candidate.photo_url).join(Race, Candidate.race_id == Race.id).join(Office, Race.office_id == Office.id)
                                              .where(Race.election_date < date(2027, 1, 1)).order_by(Race.election_date).execution_options(all_election_years=True)):
        if photo and "placeholder" not in photo and photo.startswith("/static/"):
            known[(name.casefold(), state)] = photo
    earlier.close()
    for year in (2027, 2028):
        db = SessionLocal()
        db.info["election_year"] = year
        given = total = 0
        for candidate in db.query(Candidate).join(Race).join(Office).filter(Office.type.in_([OfficeType.LIEUTENANT_GOVERNOR, OfficeType.ATTORNEY_GENERAL, OfficeType.SECRETARY_OF_STATE,
                                                                                            OfficeType.OTHER_STATEWIDE])):
            total += 1
            photo = known.get((candidate.name.casefold(), candidate.race.office.state_fips))
            if photo and candidate.photo_url != photo:
                candidate.photo_url = photo
                given += 1
        db.commit()
        db.close()
        print(f"{year}: {given} of {total} statewide candidate rows given a portrait")


if __name__ == "__main__":
    attach_photos() if "--photos" in sys.argv[1:] else build()
