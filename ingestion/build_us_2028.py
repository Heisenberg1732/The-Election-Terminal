"""Builds the 2028 U.S. Senate, House and governor elections (7 November 2028):

  ingestion/races_candidates_2028.csv    -> python -m ingestion.load_races_candidates ingestion/races_candidates_2028.csv
  ingestion/election_calendar_2028.csv   -> python -m ingestion.load_calendar ingestion/election_calendar_2028.csv
  app/static/data/us_senate_2028.json    -> the Senate class and special-election flag of each state's 2028 race (served by /api/senate-info on the 2028 map)

Same pipeline, tables and shapes as the 2026 and 2027 races: the rows go in the database (kept apart from other cycles by app/db.py's election-year scoping)
and the 2028 U.S. map drills into them with the 2026 map's own national, state, county and district views.

Sources (English Wikipedia, fetched each time this is run; nothing about who is up or who is running is written in this file):
  Senate    "2028 United States Senate elections": the summary table's rows are the seats (the Class 3 seats, and any special election in its own table,
            which states its class), with each row's declared candidates. State articles' "Declared" lists are added.
  Governor  "2028 United States gubernatorial elections": the "States" table's rows and declared candidates, plus state articles' "Declared" lists.
            Territories are not on this map.
  House     "2028 United States House of Representatives elections": every state's district table (and the District of Columbia delegate), with declared
            candidates. The district lines are the ones already loaded (those used in 2026); Maryland and New York have new maps pending as of this build,
            which would need loading when enacted.
  Date      Tuesday 7 November 2028 (2 U.S.C. 7; the articles give the same date).
  Primaries ingestion/primary_dates_2028.csv: each state's 2028 nomination primary, with the statute or election-office page it was checked against and the
            system (PARTISAN: a Democratic and a Republican primary; TOP_TWO / TOP_FOUR: one primary with every candidate). Only a state listed there gets
            primary races. People who have declared are put on their primary; the general election lists nobody until nominees exist. A state not listed keeps its
            declared candidates on the general race. A special election is treated the same way only where ingestion/special_primaries_2028.csv says (with the statute)
            that its nominations are made at the state's regular primary (Tennessee); other specials set their primary when the vacancy occurs, and so keep
            their declared candidates on the general race.
  Poll close  each state's 2026 general-election close time (ingestion/election_calendar.csv), assumed unchanged, and the same for its primary, until states
            publish 2028 calendars.

Candidate portraits already approved for the same person in the same state are carried over with:  python -m ingestion.build_us_2028 --photos
The loaders only add rows. To take out 2028 candidates the files no longer list on a race (someone moved to a primary, or removed from the article):
python -m ingestion.build_us_2028 --prune

Usage: python -m ingestion.build_us_2028
"""
from __future__ import annotations

import csv
import re
import sys
import time
from datetime import date
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
ELECTION_DAY = date(2028, 11, 7).isoformat()
WIKI = "https://en.wikipedia.org/wiki/"
SENATE_PAGE = "2028 United States Senate elections"
GOVERNOR_PAGE = "2028 United States gubernatorial elections"
HOUSE_PAGE = "2028 United States House of Representatives elections"
RACES_CSV = ROOT / "ingestion" / "races_candidates_2028.csv"
CALENDAR_CSV = ROOT / "ingestion" / "election_calendar_2028.csv"
SENATE_JSON = ROOT / "app" / "static" / "data" / "us_senate_2028.json"
PRIMARY_CSV = ROOT / "ingestion" / "primary_dates_2028.csv"
SPECIAL_PRIMARY_CSV = ROOT / "ingestion" / "special_primaries_2028.csv"
PRIMARY_PARTIES = ("DEM", "REP")
SYSTEMS = ("PARTISAN", "TOP_TWO", "TOP_FOUR")
PARTY_CODES = {"democratic": "DEM", "republican": "REP", "independent": "IND", "libertarian": "LIB", "green": "GRN"}
HEADING = re.compile(r"^(=+)\s*(.+?)\s*\1\s*$", re.M)
LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def clean(text: str) -> str:
    """Wikitext without comments, references or footnotes."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<ref[^>/]*/>", "", text)
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    return re.sub(r"\{\{efn[^{}]*(?:\{\{[^{}]*\}\}[^{}]*)*\}\}", "", text)


def plain(cell: str) -> str:
    cell = LINK.sub(lambda m: m.group(2) or m.group(1), cell)
    return re.sub(r"\s+", " ", re.sub(r"\{\{[^{}]*\}\}|'{2,}|<[^>]+>", "", cell)).strip()


def party_code(label: str) -> str:
    words = label.lower()
    return next((code for key, code in PARTY_CODES.items() if words.startswith(key)), "OTHER")


def table_candidates(row: str) -> list[tuple[str, str]]:
    """(name, party code) of each "{{Party stripe|...}}Name (Party)" line in a summary-table row: the article lists only people who are running."""
    people = []
    for line in re.findall(r"\{\{[Pp]arty stripe\|[^{}]*\}\}([^\n]*)", row):
        match = re.match(r"\s*(.*?)\s*\(([A-Za-z][A-Za-z /-]*)\)\s*$", line.split("}}")[0] if line.count("}}") and "(" not in line.split("}}")[-1] else line)
        if match and plain(match.group(1)):
            people.append((plain(match.group(1)), party_code(match.group(2))))
    return people


def sections(text: str) -> list[tuple[int, str, str]]:
    """(level, title, body) of every section; a body runs to the next heading of any level."""
    found = list(HEADING.finditer(text))
    return [(len(m.group(1)), m.group(2).strip(), text[m.end():found[i + 1].start() if i + 1 < len(found) else len(text)]) for i, m in enumerate(found)]


def section_text(text: str, title: str) -> str:
    """A section with all its sub-sections."""
    found = list(HEADING.finditer(text))
    for i, m in enumerate(found):
        if m.group(2).strip() == title:
            end = next((n.start() for n in found[i + 1:] if len(n.group(1)) <= len(m.group(1))), len(text))
            return text[m.end():end]
    raise RuntimeError(f"section {title!r} not found: the article has changed shape")


def declared(text: str) -> list[tuple[str, str]]:
    """(name, party code) of each person under a "Declared" sub-heading of a state article's party section (never potential, interested or declined)."""
    people, party, inside = [], None, False
    for _level, title, body in sections(clean(text)):
        lowered = title.lower()
        for key, code in PARTY_CODES.items():
            if lowered.startswith(key):
                party = code
        inside = lowered == "declared"
        if inside and party:
            for line in body.splitlines():
                if re.match(r"^\*(?!\*)", line):
                    name = plain(re.split(r",", line.lstrip("* "))[0])
                    if name:
                        people.append((name, party))
    return people


def sortname(row: str) -> str | None:
    """The incumbent from "{{Sortname|First|Last|...}}", or from a cell that is just the member's linked name."""
    m = re.search(r"\{\{[Ss]ortname\|([^|}]+)\|([^|}]+)", row)
    if m:
        return f"{m.group(1)} {m.group(2)}".strip()
    cell = re.search(r"^\|\s*(\[\[[^\]]+\]\])\s*$", row, re.M)
    return plain(cell.group(1)) if cell else None


def same_person(candidate: str, incumbent: str | None) -> bool:
    """Whether a candidate is the sitting member the row names: the same first and last name (middle names and initials ignored)."""
    ends = lambda name: ((words := name.casefold().replace(".", "").split())[0], words[-1])
    return bool(incumbent) and ends(candidate) == ends(incumbent)


def rows_of(table_text: str) -> list[str]:
    return re.split(r"^\|-.*$", table_text, flags=re.M)


def fetch(title: str) -> str:
    text = fetch_wikitext(title) or ""
    time.sleep(1)
    if not text:
        raise RuntimeError(f"{title}: article not fetched; keeping the existing files")
    return text


def merge(*lists: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: dict[str, tuple[str, str]] = {}
    for people in lists:
        for name, party in people:
            seen.setdefault(name.casefold(), (name, party))
    return list(seen.values())


def senate_races(states: dict[str, str]) -> list[dict]:
    """One dict per seat up: state, class, special, incumbent, candidates, source."""
    text = clean(fetch(SENATE_PAGE))
    summary = section_text(text, "Race summary")
    out = []
    for row in rows_of(summary):
        head = re.search(r"^!\s*\[\[([^\]|]*)\|([^\]]+)\]\]", row.strip(), re.M)
        if not head or head.group(2).strip() not in states:
            continue
        name, target = head.group(2).strip(), head.group(1).strip()
        special = "special election" in target.lower()
        stated = re.search(r"\(Class (\d)\)", row)
        klass = {"1": "I", "2": "II", "3": "III"}[stated.group(1)] if stated else "III"      # the regular 2028 elections are the Class 3 seats
        page = target if target and not target.startswith("#") else None
        extra = declared(fetch(page)) if page else []
        out.append({"state": states[name], "class": klass, "special": special, "incumbent": None if special else sortname(row),
                    "candidates": merge(table_candidates(row), extra), "source": WIKI + (page or SENATE_PAGE).replace(" ", "_")})
    return out


def governor_races(states: dict[str, str]) -> list[dict]:
    raw = fetch(GOVERNOR_PAGE)
    text = clean(raw)
    pages = {m.group(1) for m in re.finditer(r"2028 ([A-Z][A-Za-z ]+?) gubernatorial election(?=[}|\]])", text)}      # state articles linked outside comments
    table = section_text(text, "States") if any(t == "States" for _l, t, _b in sections(text)) else section_text(text, "Race summary")
    out = []
    for row in rows_of(table):
        head = re.search(r"^!\s*\[\[#([^\]|]+)\|([^\]]+)\]\]", row.strip(), re.M)
        if not head or head.group(2).strip() not in states:
            continue
        name = head.group(2).strip()
        page = f"2028 {name} gubernatorial election" if name in pages else None
        extra = declared(fetch(page)) if page else []
        out.append({"state": states[name], "incumbent": sortname(row), "candidates": merge(table_candidates(row), extra),
                    "source": WIKI + (page or GOVERNOR_PAGE).replace(" ", "_")})
    return out


def house_races(abbrs: set[str]) -> list[dict]:
    """One dict per district row of the state tables: state, district ('01'.., '00' at large, '98' the D.C. delegate), incumbent, candidates."""
    text = clean(fetch(HOUSE_PAGE))
    out: dict[tuple[str, str], dict] = {}
    for row in rows_of(text):
        head = re.search(r"^!\s*\{\{[Uu]shr\|([A-Z]{2})\|([^|}]+)", row.strip(), re.M)
        if not head or head.group(1) not in abbrs:
            continue
        abbr, label = head.group(1), head.group(2).strip().upper()
        district = "98" if abbr == "DC" else "00" if label in ("AL", "0") else label.zfill(2) if label.isdigit() else None
        if district is None:
            continue
        found = out.setdefault((abbr, district), {"state": abbr, "district": district, "incumbent": sortname(row), "candidates": [],
                                                   "source": WIKI + HOUSE_PAGE.replace(" ", "_")})
        found["candidates"] = merge(found["candidates"], table_candidates(row))
    return list(out.values())


def primaries() -> dict[str, dict]:
    """{state abbr: its row of primary_dates_2028.csv}. Every row names the page its date was checked against."""
    with open(PRIMARY_CSV, newline="", encoding="utf-8") as f:
        found = {r["state_abbr"]: r for r in csv.DictReader(f)}
    for abbr, row in found.items():
        day = date.fromisoformat(row["election_date"])
        if day.year != 2028 or day.isoformat() >= ELECTION_DAY or row["system"] not in SYSTEMS or not row["source_url"].startswith("https://"):
            raise RuntimeError(f"{abbr}: unusable primary row {row}")
    return found


def special_primaries() -> set[str]:
    """States whose 2028 special Senate election is nominated at the regular primary, each with the statute that says so."""
    with open(SPECIAL_PRIMARY_CSV, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        if not row["source_url"].startswith("https://") or not row["rule"].strip():
            raise RuntimeError(f"{row['state_abbr']}: unusable special-primary row {row}")
    return {row["state_abbr"] for row in rows}


def race_rows(race: dict, office: str, primary: dict | None, district: str = "", special: bool = False) -> list[list[str]]:
    """The CSV rows of one seat: its general election, and its primaries where the state's date is known."""
    out = []

    def add(election_type: str, party: str, day: str, people: list[tuple[str, str]]) -> None:
        base = [race["state"], office, district, election_type, party, day, "false"]
        if not people:
            out.append(base + ["", "", "", "", race["source"], str(special).lower()])
        for name, candidate_party in people:
            out.append(base + [name, candidate_party, str(same_person(name, race.get("incumbent"))).lower(), "false", race["source"], str(special).lower()])

    if primary is None:
        add("GENERAL", "", ELECTION_DAY, race["candidates"])
        return out
    if primary["system"] == "PARTISAN":
        for party in PRIMARY_PARTIES:
            add("PRIMARY", party, primary["election_date"], [c for c in race["candidates"] if c[1] == party])
        add("GENERAL", "", ELECTION_DAY, [c for c in race["candidates"] if c[1] not in PRIMARY_PARTIES])      # no primary of theirs is listed here
    else:
        add("PRIMARY", "", primary["election_date"], race["candidates"])
        add("GENERAL", "", ELECTION_DAY, [])
    return out


def calendar_rows(abbrs: set[str], primary_days: dict[str, str]) -> list[list[str]]:
    with open(ROOT / "ingestion" / "election_calendar.csv", newline="", encoding="utf-8") as f:
        known = [r for r in csv.DictReader(f) if r["state_abbr"] in abbrs and r["election_date"] == "2026-11-03"]
    out = []
    for abbr in sorted(abbrs):
        general = [r for r in known if r["state_abbr"] == abbr]
        if not general:
            raise RuntimeError(f"no 2026 general poll-close time for {abbr}")
        for day in [primary_days[abbr], ELECTION_DAY] if abbr in primary_days else [ELECTION_DAY]:
            note = ("2026 general-election close time (ingestion/election_calendar.csv), assumed unchanged for 2028"
                    + (" and the same for the primary" if day != ELECTION_DAY else "") + ", until the state publishes its 2028 calendar.")
            out += [[abbr, day, r["local_close_time"], r["timezone"], r.get("region_label") or "", note, r.get("source_url") or "", r.get("reports_progressively") or "false"] for r in general]
    return out


def build() -> None:
    from app.db import SessionLocal
    from app.models.election import State

    db = SessionLocal()
    try:
        states = {s.name: s.abbr for s in db.query(State).all()}
    finally:
        db.close()
    abbrs = set(states.values())
    senate, governors, house = senate_races(states), governor_races(states), house_races(abbrs)
    # A wrong parse must never replace good files: the chambers have fixed sizes.
    regular = [r for r in senate if not r["special"]]
    voting = [r for r in house if r["state"] != "DC"]
    if not 33 <= len(regular) <= 34 or len({r["state"] for r in regular}) != len(regular) or len(voting) != 435 or not 9 <= len(governors) <= 14:
        raise RuntimeError(f"unexpected counts (Senate {len(regular)} + {len(senate) - len(regular)} special, House {len(voting)}, governors {len(governors)}); keeping the existing files")

    dates = primaries()
    regular_primary_specials = special_primaries()
    rows = []
    for race in sorted(senate, key=lambda r: r["state"]):
        has_primary = not race["special"] or race["state"] in regular_primary_specials
        rows += race_rows(race, "SENATE", dates.get(race["state"]) if has_primary else None, special=race["special"])
    for race in sorted(governors, key=lambda r: r["state"]):
        rows += race_rows(race, "GOVERNOR", dates.get(race["state"]))
    for race in sorted(house, key=lambda r: (r["state"], r["district"])):
        rows += race_rows(race, "HOUSE", dates.get(race["state"]), race["district"])
    with open(RACES_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["state_abbr", "office_type", "district", "election_type", "party", "election_date", "is_runoff", "candidate_name", "candidate_party",
                    "incumbent", "withdrawn", "source_url", "is_special"])
        w.writerows(rows)
    with open(CALENDAR_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["state_abbr", "election_date", "local_close_time", "timezone", "region_label", "notes", "source_url", "reports_progressively"])
        up = {r["state"] for r in senate + governors + house}
        w.writerows(calendar_rows(up, {abbr: row["election_date"] for abbr, row in dates.items() if abbr in up}))
    atomic_write_json(SENATE_JSON, {"year": 2028, "states": {r["state"]: {"class": r["class"], "special": r["special"], "source_url": r["source"]} for r in senate}})
    print(f"Senate {len(regular)} + {len(senate) - len(regular)} special; governors {len(governors)}; House {len(voting)} + {len(house) - len(voting)} delegate")
    for race in senate + governors + house:
        if race["candidates"]:
            print("  ", race["state"], race.get("district") or ("special" if race.get("special") else "Senate" if "class" in race else "governor"), race["candidates"])


def prune() -> None:
    """Removes 2028 candidates the CSV no longer lists on their race. Only rows nothing hangs on (no results, no polls) are removed."""
    from app.db import SessionLocal
    from app.models.election import Candidate, PollResponse, Race, ResultSnapshot

    with open(RACES_CSV, newline="", encoding="utf-8") as f:
        listed = {(r["state_abbr"], r["office_type"], r["district"], r["election_type"], r["party"], r["election_date"], r["candidate_name"]) for r in csv.DictReader(f) if r["candidate_name"]}
    db = SessionLocal()
    db.info["election_year"] = 2028
    stale = {}
    for candidate in db.query(Candidate).join(Race).all():
        race = candidate.race
        key = (race.office.state.abbr, race.office.type.value, race.office.district or "", race.election_type.value, race.party or "", race.election_date.isoformat(), candidate.name)
        if key not in listed:
            stale[candidate] = key
    # (results are looked up by race, which is indexed; the results table is very large)
    voted = {i for (i,) in db.query(ResultSnapshot.candidate_id).filter(ResultSnapshot.race_id.in_([c.race_id for c in stale])).distinct()} if stale else set()
    polled = {i for (i,) in db.query(PollResponse.candidate_id).filter(PollResponse.candidate_id.in_([c.id for c in stale])).distinct()} if stale else set()
    removed = []
    for candidate, key in stale.items():
        if candidate.id in voted or candidate.id in polled:
            print("kept (has results or polls):", key)
            continue
        removed.append((candidate.id, key))
    if removed:      # deleted in one statement: removing them one by one would make the ORM read each one's results by candidate, a scan of the whole table
        db.query(Candidate).filter(Candidate.id.in_([i for i, _key in removed])).delete(synchronize_session=False)
    removed = [key for _id, key in removed]
    db.commit()
    db.close()
    print(f"removed {len(removed)} candidate rows no longer listed: {removed}")


def attach_photos() -> None:
    """Gives each 2028 candidate the portrait the same person (same name, same state) already has on an earlier race. Never matches on name alone."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models.election import Candidate, Office, Race

    earlier = SessionLocal()
    known: dict[tuple[str, str], str] = {}
    for name, state, photo in earlier.execute(select(Candidate.name, Office.state_fips, Candidate.photo_url).join(Race, Candidate.race_id == Race.id).join(Office, Race.office_id == Office.id)
                                              .where(Race.election_date < date(2027, 1, 1)).order_by(Race.election_date).execution_options(all_election_years=True)):
        if photo and "placeholder" not in photo and photo.startswith("/static/"):
            known[(name.casefold(), state)] = photo
    earlier.close()
    db = SessionLocal()
    db.info["election_year"] = 2028
    given = total = 0
    for candidate in db.query(Candidate).join(Race).all():
        total += 1
        photo = known.get((candidate.name.casefold(), candidate.race.office.state_fips))
        if photo and candidate.photo_url != photo:
            candidate.photo_url = photo
            given += 1
    db.commit()
    db.close()
    print(f"{given} of {total} candidate rows given a portrait")


if __name__ == "__main__":
    {"--photos": attach_photos, "--prune": prune}.get(next(iter(sys.argv[1:]), ""), build)()
