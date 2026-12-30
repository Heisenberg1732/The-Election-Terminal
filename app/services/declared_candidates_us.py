"""Keeps the upcoming U.S. races (2027 and 2028: Senate, governor, House, and the statewide offices lieutenant governor, attorney general, secretary of state, treasurer
and auditor) and the 2028 presidential lists at what Wikipedia lists as declared.

For each seat: the state's own article (its "Declared" lists) and, for 2028, the seat's row in the national summary article. A person goes on the primary of
their party where the state has party primaries, on the one ballot where it has a top-two primary or none, and otherwise on the general election. Nobody is
added to a general election once its state's primary day has passed (nominees come from the count, not from a list of who once declared).

Safety: a read that fails changes nothing; a name leaves a race only when the article that listed the seat was actually read; a race is never emptied of three
or more people by one read; a candidate with results or polls is marked withdrawn rather than removed. Races are never created here.

    python -m app.services.declared_candidates_us [--apply]      (without --apply it only says what it would change)
"""
from __future__ import annotations

import json
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from sqlalchemy import select

from app.services.local_places import LOCAL_PLACE_FIPS
from app.db import SessionLocal
from app.models.election import Candidate, ElectionType, Office, OfficeType, PollResponse, Race, ResultSnapshot, State
from app.services import declared_candidates as dc
from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json
from ingestion.build_us_2028 import clean as table_clean, rows_of, same_person, section_text, sections as table_sections, sortname, table_candidates
from ingestion.build_us_statewide import KINDS as STATEWIDE_KINDS, article_title as statewide_article, read_list as read_statewide

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
PRESIDENT_FILE = ROOT / "app" / "static" / "data" / "us_president_2028_candidates.json"
CONFIRMED_FILE = ROOT / "ingestion" / "declared_candidates_confirmed.json"
SENATE_ROSTER = "https://www.senate.gov/general/contact_information/senators_cfm.xml"
YEARS = (2027, 2028)
STATEWIDE = (OfficeType.LIEUTENANT_GOVERNOR, OfficeType.ATTORNEY_GENERAL, OfficeType.SECRETARY_OF_STATE, OfficeType.OTHER_STATEWIDE)
OFFICES = (OfficeType.SENATE, OfficeType.SENATE_SPECIAL, OfficeType.GOVERNOR, OfficeType.HOUSE, *STATEWIDE)
SENATE_TABLE = "2028 United States Senate elections"
GOVERNOR_TABLE = "2028 United States gubernatorial elections"
HOUSE_TABLE = "2028 United States House of Representatives elections"
PRESIDENT_PAGES = {"DEM": "2028 Democratic Party presidential primaries", "REP": "2028 Republican Party presidential primaries",
                   "GENERAL": "2028 United States presidential election"}
PARTY_WORDS = {"democratic": "DEM", "democrat": "DEM", "d": "DEM", "dfl": "DEM", "democratic–farmer–labor": "DEM", "democratic-farmer-labor": "DEM",
               "republican": "REP", "r": "REP", "independent": "IND", "i": "IND", "nonpartisan": "IND", "libertarian": "LIB", "l": "LIB",
               "green": "GRN", "g": "GRN"}
THIRD_PARTIES = ("constitution", "forward", "working families", "conservative", "american solidarity", "socialist", "reform", "prohibition", "alliance",
                 "natural law", "unity", "american independent", "peace and freedom", "no labels", "independent american", "veterans")
NEUTRAL = "#8a8f98"


@dataclass
class Listing:
    """Who the articles list for one seat. `complete`: the article covering the seat was read, so a name it no longer lists can be taken off."""
    people: dict[str, tuple[str, str]] = field(default_factory=dict)      # folded name -> (name, party code)
    complete: bool = False
    incumbent: str | None = None
    source: str = ""
    sitting: str | None = None          # a listed person the official roster shows holding the seat now (the incumbent flag is set from this, never taken away)

    def add(self, name: str, party: str) -> None:
        key = fold(name)
        if key not in self.people and not any(same_person(name, held) for held, _p in self.people.values()):
            self.people[key] = (name, party)


def fold(name: str) -> str:
    return re.sub(r"\W", "", name.casefold())


def party_word(text: str | None) -> str | None:
    if not text:
        return None
    return PARTY_WORDS.get(re.sub(r"\s+party$", "", text.strip().casefold()))


def party_heading(heading: str) -> str | None:
    low = heading.casefold()
    for word, code in (("democrat", "DEM"), ("republican", "REP"), ("independent american", "OTHER"), ("independent", "IND"), ("libertarian", "LIB"), ("green", "GRN")):
        if low.startswith(word):
            return code
    return "OTHER" if re.search(r"\bparty\b", low) and "third" not in low or low.startswith(THIRD_PARTIES) else None


def party_of(person: dc.Person) -> str:
    code = party_word(person.paren)
    if code:
        return code
    for heading in reversed(person.headings):
        code = party_heading(heading)
        if code:
            return code
    return "OTHER"


# ---------- reading the articles ----------

def seat_id(office: Office) -> str | None:
    """The third part of a seat's key: the district of a House seat; for a statewide office other than governor, which kind of office it is (a state has several
    OTHER_STATEWIDE offices: only the treasurer and the auditor have a national list to follow). None: the seat is not one this module keeps."""
    if office.type != OfficeType.OTHER_STATEWIDE:
        return office.district or ""
    title = (office.title or "").casefold()
    return "STATE_TREASURER" if "treasurer" in title else "STATE_AUDITOR" if "auditor" in title and "court" not in title else None


def state_titles(year: int, office: OfficeType, name: str, district: str, special: bool) -> str | None:
    if office in STATEWIDE:
        return None                       # read from the national lists, not from a state article
    if office == OfficeType.GOVERNOR:
        return f"{year} {name} gubernatorial election"
    if office in (OfficeType.SENATE, OfficeType.SENATE_SPECIAL):
        kind = "special election" if special or office == OfficeType.SENATE_SPECIAL else "election"
        return f"{year} United States Senate {kind} in {name}"
    place = f"the {name}" if name == "District of Columbia" else name
    one = district in ("00", "98")
    return f"{year} United States House of Representatives election{'' if one else 's'} in {place}"


def national_rows(year: int, pages: dict, states: dict[str, str]) -> tuple[dict[tuple[str, OfficeType, str], Listing], set[tuple[str, OfficeType]]]:
    """2028's three summary articles: {seat: listing}, and the (state, office) pairs whose seat is a special election."""
    out: dict[tuple[str, OfficeType, str], Listing] = {}
    special: set[tuple[str, OfficeType]] = set()
    if year != 2028:
        return out, special

    def put(abbr: str, office: OfficeType, district: str, row: str, source: str) -> None:
        found = out.setdefault((abbr, office, district), Listing(complete=True, incumbent=sortname(row), source=source))
        for name, party in table_candidates(row):
            found.add(name, party)

    for title, office in ((SENATE_TABLE, OfficeType.SENATE), (GOVERNOR_TABLE, OfficeType.GOVERNOR), (HOUSE_TABLE, OfficeType.HOUSE)):
        page = pages.get(title)
        if not page:
            continue
        text = table_clean(page[1])
        try:
            if office == OfficeType.SENATE:
                text = section_text(text, "Race summary")
            elif office == OfficeType.GOVERNOR:
                text = section_text(text, "States" if any(t == "States" for _l, t, _b in table_sections(text)) else "Race summary")
        except RuntimeError:
            logger.warning("Declared candidates: %s has changed shape", title)
            continue
        source = "https://en.wikipedia.org/wiki/" + title.replace(" ", "_")
        for row in rows_of(text):
            if office == OfficeType.HOUSE:
                head = re.search(r"^!\s*\{\{[Uu]shr\|([A-Z]{2})\|([^|}]+)", row.strip(), re.M)
                if head:
                    label = head.group(2).strip().upper()
                    district = "98" if head.group(1) == "DC" else "00" if label in ("AL", "0") else label.zfill(2) if label.isdigit() else None
                    if district:
                        put(head.group(1), office, district, row, source)
                continue
            head = re.search(r"^!\s*\[\[([^\]|]*)\|([^\]]+)\]\]", row.strip(), re.M)
            if head and head.group(2).strip() in states:
                abbr = states[head.group(2).strip()]
                if "special election" in head.group(1).lower():
                    special.add((abbr, office))
                    put(abbr, office, "", row, source)
                    out[(abbr, office, "")].incumbent = None
                else:
                    put(abbr, office, "", row, source)
    return out, special


def collect(year: int, seats: list[tuple[str, str, OfficeType, str]], states: dict[str, str], *, fetch=dc.fetch_articles, confirmed: list[dict] | None = None,
            roster=None) -> dict[tuple[str, OfficeType, str], Listing]:
    """{(state abbr, office type, district): who is listed} for the seats given as (abbr, state name, office type, district)."""
    national = fetch([SENATE_TABLE, GOVERNOR_TABLE, HOUSE_TABLE]) if year == 2028 else {}
    listings, special = national_rows(year, national, states)
    if any(office in STATEWIDE for _a, _n, office, _d in seats):
        lists = {kind: statewide_article(year, kind) for kind in STATEWIDE_KINDS}
        read = fetch(sorted(lists.values()))
        for kind, title in lists.items():
            page = read.get(title)
            if not page:
                continue                  # (there is no 2028 attorney general list: those seats are left as they are)
            try:
                found = read_statewide(year, kind, states, text=page[1])
            except RuntimeError:
                logger.warning("Declared candidates: %s has changed shape", title)
                continue
            for seat in found:
                listing = Listing(complete=True, incumbent=seat["incumbent"], source=seat["source"])
                for name, party in seat["candidates"]:
                    listing.add(name, party)
                listings[(seat["state"], OfficeType(STATEWIDE_KINDS[kind][0]), kind if STATEWIDE_KINDS[kind][2] else "")] = listing
    titles = {(abbr, office, district): state_titles(year, office, name, district, (abbr, office) in special) for abbr, name, office, district in seats}
    names = {abbr: name for abbr, name, _o, _d in seats}
    pages = fetch(sorted({t for t in titles.values() if t}))
    parsed: dict[str, list[dc.Person]] = {}
    for key, title in titles.items():
        abbr, office, district = key
        page = pages.get(title) if title else None
        if not page or names[abbr] not in page[0]:           # a redirect to a national article is not this state's article
            continue
        if title not in parsed:
            parsed[title] = dc.declared_people(page[1])
        people = parsed[title]
        if office == OfficeType.HOUSE and district not in ("00", "98"):
            wanted = re.compile(rf"^district {int(district)}$", re.I)
            people = [p for p in people if any(wanted.match(h) for h in p.headings)]
        listing = listings.setdefault(key, Listing())
        listing.complete = True
        listing.source = "https://en.wikipedia.org/wiki/" + page[0].replace(" ", "_")
        for person in people:
            listing.add(person.name, party_of(person))
    add_confirmed(year, listings, entries=confirmed, roster=roster or senate_roster)
    return listings


# ---------- people the owner has confirmed ----------

def confirmed_entries(year: int, path: Path = CONFIRMED_FILE) -> list[dict]:
    """The sourced rows of declared_candidates_confirmed.json for one year (a row without a source or a quote is ignored)."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("entries", [])
    except (OSError, ValueError):
        return []
    return [r for r in rows if r.get("year") == year and r.get("name") and r.get("source") and r.get("quote") and r.get("office") in OfficeType.__members__]


def senate_roster(get=None) -> set[tuple[str, str, str]]:
    """{(state abbr, folded last name, folded first name)} of the sitting senators, from the Senate's own member list. Raises when it cannot be read."""
    import httpx
    import xml.etree.ElementTree as ET
    if get is None:
        response = httpx.get(SENATE_ROSTER, headers={"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}, timeout=30, follow_redirects=False)
        response.raise_for_status()
        text = response.text
    else:
        text = get(SENATE_ROSTER)
    root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    members = {((m.findtext("state") or "").strip(), fold(m.findtext("last_name") or ""), fold(m.findtext("first_name") or "")) for m in root.iter("member")}
    members.discard(("", "", ""))
    if len(members) < 90:
        raise ValueError("the Senate roster read as too short to trust")
    return members


def sits_now(entry: dict, roster: set[tuple[str, str, str]]) -> bool:
    words = entry["name"].split()
    last, first = fold(words[-1]), fold(words[0])
    return any(state == entry["state"] and l == last and (f.startswith(first) or first.startswith(f)) for state, l, f in roster)


def add_confirmed(year: int, listings: dict[tuple[str, OfficeType, str], Listing], *, entries: list[dict] | None = None, roster=senate_roster) -> None:
    """Puts the owner-confirmed people on their seat's listing, and marks the one the Senate's own roster shows sitting."""
    entries = confirmed_entries(year) if entries is None else entries
    sitting: set[tuple[str, str, str]] | None = None
    for entry in entries:
        key = (entry["state"], OfficeType[entry["office"]], entry.get("district") or "")
        listing = listings.setdefault(key, Listing())
        listing.add(entry["name"], entry.get("party") or "OTHER")
        if entry.get("incumbent_when") == "senate_roster":
            try:
                sitting = roster() if sitting is None else sitting
            except Exception:
                logger.warning("Declared candidates: the Senate roster could not be read; %s is not marked incumbent", entry["name"])
                continue
            if sits_now(entry, sitting):
                listing.sitting = entry["name"]


# ---------- the database ----------

def wanted_for(races: list[Race], listing: Listing, today: date) -> dict[int, list[tuple[str, str]]]:
    """{race id: who belongs on it} for the races of one seat that may be rewritten today."""
    people = list(listing.people.values())
    primaries = [r for r in races if r.election_type == ElectionType.PRIMARY and not r.is_runoff]
    generals = [r for r in races if r.election_type == ElectionType.GENERAL and not r.is_runoff]
    out: dict[int, list[tuple[str, str]]] = {}
    one_ballot = [r for r in primaries if not r.party]
    for race in primaries:
        if race.election_date >= today:
            out[race.id] = people if not race.party else [p for p in people if p[1] == race.party]
    if any(r.election_date < today for r in primaries):
        return out                                          # the general now takes its names from the primaries' result
    nominating = {r.party for r in primaries if r.party}
    for race in generals:
        if race.election_date >= today:
            out[race.id] = [] if one_ballot else [p for p in people if p[1] not in nominating]
    return out


def earlier_photos(db) -> dict[tuple[str, str], str]:
    """(folded name, state fips) -> the portrait that person already has on a race there. Never matched on the name alone."""
    known: dict[tuple[str, str], str] = {}
    rows = db.execute(select(Candidate.name, Office.state_fips, Candidate.photo_url).join(Race, Candidate.race_id == Race.id).join(Office, Race.office_id == Office.id)
                      .where(Candidate.photo_url.like("/static/%")).order_by(Race.election_date).execution_options(all_election_years=True))
    for name, state, photo in rows:
        if "placeholder" not in photo:
            known[(fold(name), state)] = photo
    return known


def write_races(db, year: int, listings: dict[tuple[str, OfficeType, str], Listing], today: date, photos: dict[tuple[str, str], str]) -> list[str]:
    changes: list[str] = []
    abbr_of = {s.fips: s.abbr for s in db.query(State).all()}
    seats: dict[int, list[Race]] = {}
    for race in db.query(Race).join(Office).filter(Office.type.in_(OFFICES), Race.election_date >= date(year, 1, 1)).all():
        seats.setdefault(race.office_id, []).append(race)
    for races in seats.values():
        office = races[0].office
        seat = seat_id(office)
        if seat is None:
            continue
        key = (abbr_of.get(office.state_fips), office.type, seat)
        listing = listings.get(key)
        if listing is None:
            continue
        for race_id, people in wanted_for(races, listing, today).items():
            race = next(r for r in races if r.id == race_id)
            label = f"{key[0]} {office.type.value}{' ' + key[2] if key[2] else ''} {race.election_type.value}{' ' + race.party if race.party else ''}"
            held = db.query(Candidate).filter(Candidate.race_id == race.id).all()
            unmatched = list(held)
            for name, party in people:
                row = next((c for c in unmatched if fold(c.name) == fold(name)), None) or next((c for c in unmatched if same_person(c.name, name)), None)
                if row is None:
                    db.add(Candidate(race_id=race.id, name=name, party=party, incumbent=same_person(name, listing.incumbent) or same_person(name, listing.sitting), withdrawn=False,
                                     photo_url=photos.get((fold(name), office.state_fips))))
                    changes.append(f"+ {label}: {name} ({party})")
                    continue
                unmatched.remove(row)
                if row.withdrawn:
                    row.withdrawn = False
                    changes.append(f"back {label}: {row.name}")
                if party not in ("OTHER", "NP") and row.party != party:      # an unstated party never replaces a stated one
                    row.party = party
                    changes.append(f"party {label}: {row.name} -> {party}")
                if listing.sitting and same_person(row.name, listing.sitting) and not row.incumbent:
                    row.incumbent = True
                    changes.append(f"incumbent {label}: {row.name} now holds the seat")
                if not row.photo_url and photos.get((fold(name), office.state_fips)):
                    row.photo_url = photos[(fold(name), office.state_fips)]
            gone = [c for c in unmatched if not c.withdrawn]
            if not gone or not listing.complete:
                continue
            if not people and len([c for c in held if not c.withdrawn]) >= 3:
                logger.warning("Declared candidates: %s now reads as nobody; keeping the list held", label)
                continue
            ids = [c.id for c in gone]
            used = {i for (i,) in db.query(ResultSnapshot.candidate_id).filter(ResultSnapshot.race_id == race.id).distinct()}       # by race: the indexed column
            used |= {i for (i,) in db.query(PollResponse.candidate_id).filter(PollResponse.candidate_id.in_(ids)).distinct()}
            for row in gone:
                if row.id in used:
                    row.withdrawn = True
                    changes.append(f"withdrawn {label}: {row.name}")
                else:
                    db.query(Candidate).filter(Candidate.id == row.id).delete(synchronize_session=False)      # not db.delete(): that reads every result by candidate
                    db.expunge(row)
                    changes.append(f"- {label}: {row.name}")
    return changes


def sync_races(*, apply: bool = True, fetch=dc.fetch_articles, today: date | None = None, session_factory=SessionLocal, confirmed: list[dict] | None = None, roster=None) -> list[str]:
    today = today or date.today()
    changes: list[str] = []
    for year in YEARS:
        db = session_factory()
        db.info["election_year"] = year
        try:
            states = {s.name: s.abbr for s in db.query(State).all()}
            name_of = {s.fips: (s.abbr, s.name) for s in db.query(State).all()}
            seats = sorted({(*name_of[r.office.state_fips], r.office.type, seat_id(r.office))
                            for r in db.query(Race).join(Office).filter(Office.type.in_(OFFICES), Race.election_date >= today).all()
                            if seat_id(r.office) is not None and r.office.state_fips not in LOCAL_PLACE_FIPS},      # a city's mayor: declared_candidates_city
                           key=lambda s: (s[0], s[2].value, s[3]))
            if not seats:
                continue
            db.rollback()                                    # no database transaction is held open while the articles are read
            listings = collect(year, seats, states, fetch=fetch, confirmed=confirmed, roster=roster)
            changes += write_races(db, year, listings, today, earlier_photos(db))
            db.commit() if apply else db.rollback()
        finally:
            db.close()
    return changes


# ---------- the 2028 presidential lists ----------

def president_rows(people: list[dc.Person], party: str | None) -> list[dict]:
    rows, seen = [], set()
    for person in people:
        if fold(person.name) in seen:
            continue
        seen.add(fold(person.name))
        code = party or party_of(person)
        if not party and code in ("DEM", "REP"):
            continue                                        # the two parties' fields are on their primary maps until each has a nominee
        label = next((h for h in reversed(person.headings) if h.casefold().endswith("party")), None) if code == "OTHER" else None
        rows.append({"name": person.name, "party": code, "partyName": label, "note": person.note, "photo": portrait_manifest.canonical_for(person.name)})
    return rows


def sync_president(*, fetch=dc.fetch_articles, path: Path = PRESIDENT_FILE) -> list[str]:
    pages = fetch(list(PRESIDENT_PAGES.values()))
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        current = {}
    new = {"basis": "declared", "sources": {k: "https://en.wikipedia.org/wiki/" + t.replace(" ", "_") for k, t in PRESIDENT_PAGES.items()}}
    changes = []
    for key, title in PRESIDENT_PAGES.items():
        page = pages.get(title)
        held = current.get(key) or []
        rows = president_rows(dc.declared_people(page[1]), None if key == "GENERAL" else key) if page else held
        if not rows and len(held) > 1:
            logger.warning("Declared candidates: %s now reads as nobody; keeping the %d held", title, len(held))
            rows = held
        new[key] = rows
        if [r["name"] for r in rows] != [r["name"] for r in held]:
            changes.append(f"president {key}: {len(rows)} listed")
    if new != current:
        atomic_write_json(path, new)
    return changes


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    apply = "--apply" in sys.argv[1:]
    found = sync_races(apply=apply)
    print(*found, sep="\n")
    print(f"{len(found)} changes {'written' if apply else '(not written: add --apply)'}")
    if apply:
        print(*sync_president(), sep="\n")
