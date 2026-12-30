"""Who is running in the city mayoral elections still to come (owner, 2026-12-26), from each city's own English Wikipedia election article, else the Candidates column of the
year's "<year> United States local elections" table. The seats are the ingestion/local_elections files that carry an "upcoming" section; the writing is the statewide
updater's (declared_candidates_us.write_races), so a failed read changes nothing and a seat's list is never emptied of three or more names at once.

    python -m app.services.declared_candidates_city            (preview)
    python -m app.services.declared_candidates_city --apply

A candidate's party is shown only where a source states it ("NP" otherwise): ingestion/city_candidate_parties.json, else what the article says of them (in parentheses after the name,
or closing their entry: "''(Democratic)''").
"""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import date, timedelta

from app.db import SessionLocal
from app.models.election import OfficeType
from app.services import declared_candidates as dc
from app.services import declared_candidates_us as us
from app.services.local_places import DATA_DIR

logger = logging.getLogger(__name__)

PARTIES_FILE = DATA_DIR.parent / "city_candidate_parties.json"
# A heading whose own text is a list of the people running (a city article often has no "Declared" heading above its table).
LIST_HEADING = re.compile(r"^((major|minor|other|certified|qualified|official|declared|announced|general election|primary election|first round) )?candidates$|^(declared|announced)$|^on (the )?ballot$", re.I)
PARTY_CODES = {"Democratic": "DEM", "Republican": "REP", "Independent": "IND", "Libertarian": "LIB", "Green": "GRN"}
_NAMED = "|".join(PARTY_CODES)
PARTY_LABEL = re.compile(rf"(?:''\(\s*(?:\[\[[^|\]]*\|)?({_NAMED})(?: Party)?(?:\]\])?\s*\)''|\(({_NAMED})\))\s*$")
TABLE = re.compile(r"^\s*\{\|.*?^\s*\|\}", re.M | re.S)
FILE_LINK = re.compile(r"\[\[\s*(?:File|Image):(?:[^\[\]]|\[\[[^\[\]]*\]\])*\]\]", re.I)


def upcoming_cities(folder=DATA_DIR) -> list[dict]:
    """Every city file of an election still to come."""
    out = []
    for path in sorted(folder.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("upcoming"):
            out.append(data)
    return out


def titles_of(data: dict) -> list[str]:
    """The city's article title, and the form with a comma after the state that Wikipedia uses for some years ("Portland, Oregon, mayoral election")."""
    title = data["upcoming"]["article"]
    with_comma = re.sub(r"(, [A-Z][A-Za-z ]+) mayoral election$", r"\1, mayoral election", title)
    return [title] if with_comma == title else [title, with_comma]


def year_of(data: dict) -> int:
    return int(min(race["date"] for race in data["races"])[:4])


def _table_names(body: str) -> list[str]:
    """The first cell of each row of a candidate table: the person, under a photograph in many of them."""
    names = []
    for table in TABLE.findall(body):
        for row in re.split(r"^\s*\|-.*$", table, flags=re.M):
            cells = re.split(r"^\s*[|!](?![}+-])|\|\||!!", row.strip(), flags=re.M)
            for cell in (c for c in cells if c.strip()):
                if re.search(r'scope\s*=\s*"?col|^\s*\{\|', cell):
                    break
                cell = FILE_LINK.sub("", cell)
                cell = re.sub(r'^\s*(?:(?:scope|style|class|data-sort-value|align|rowspan|colspan|bgcolor)\s*=\s*(?:"[^"]*"|\{\{[^{}]*\}\}|[^\s|]+)\s*)+\|', "", cell)
                parts = [p for p in re.split(r"<br\s*/?>", cell) if re.sub(r"\{\{[^{}]*\}\}|\s|'", "", p)]
                if not parts:
                    continue
                person = dc.person_of(parts[-1].strip())
                if person and person[0].casefold() not in ("candidate", "name", "portrait", "photo", "image", "party"):
                    names.append(parts[-1].strip())
                break
    return names


def article_people(text: str, under: str | None = None) -> list[dc.Person]:
    """Everybody a city's article lists as running: its "Declared" sections, and the tables and lists directly under a "Candidates" heading."""
    people = {us.fold(p.name): p for p in dc.declared_people(text, under=under)}
    for _level, title, headings, body in dc.sections(dc.clean(text)):
        if not LIST_HEADING.match(title) or any(dc.NOT_RUNNING.search(h) for h in headings):
            continue
        if under and not any(re.search(under, h, re.I) for h in headings):
            continue
        entries = [(line, group) for line, group in dc._list_entries(body)] + [(name, None) for name in _table_names(body)]
        for line, group in entries:
            parsed = dc.person_of(line)
            if parsed:
                name, article, paren, note = parsed
                people.setdefault(us.fold(name), dc.Person(name, article, paren, headings, group, note))
    return list(people.values())


def table_people(text: str, city: str, state: str) -> list[dc.Person] | None:
    """The Candidates column of the national local-elections article for one city; None when the city has no row."""
    for row in re.split(r"\n\|-", dc.clean(text)):
        head = re.search(r"^!\s*\[\[[^\]|]*\|([^\]]+)\]\]", row.strip(), re.M)
        if not head or head.group(1).split(",")[0].strip() != city or not head.group(1).strip().endswith(state):
            continue
        lists = re.findall(r"\{\{\s*[Pp]lainlist\s*\|(.*?)\n\}\}", row, re.S) or [row]
        people = []
        for line in lists[-1].splitlines():
            if not line.lstrip().startswith("*"):
                continue
            parsed = dc.person_of(line)
            if parsed:
                name, article, paren, note = parsed
                people.append(dc.Person(name, article, paren, (), None, note))
        return people
    return None


def party_of(person: dc.Person) -> str:
    if (person.paren or "").strip().casefold() in ("nonpartisan", "non-partisan", "np"):
        return "NP"
    code = us.party_of(person)
    return "NP" if code == "OTHER" else code


def labelled_parties(text: str) -> dict[str, str]:
    """{folded name: party code} for list entries that close with the person's party, as many city articles write it."""
    out = {}
    for line in dc.clean(text).splitlines():
        label = PARTY_LABEL.search(line) if line.startswith("*") else None
        parsed = dc.person_of(line.lstrip("* ")) if label else None
        if parsed:
            out[us.fold(parsed[0])] = PARTY_CODES[label.group(1) or label.group(2)]
    return out


def listing_for(data: dict, pages: dict, confirmed_parties: dict) -> us.Listing | None:
    """Who is listed for one city, or None when nothing that covers it could be read."""
    info, year = data["upcoming"], year_of(data)
    name = data["name"].split(" (")[0]
    page = next((pages[title] for title in titles_of(data) if pages.get(title)), None)
    people, source = [], ""
    labels = labelled_parties(page[1]) if page else {}
    if page:
        # a redirect to the city's all-years article: only the part headed with this year counts
        under = None if str(year) in page[0] else rf"\b{year}\b"
        people = article_people(page[1], under=under)
        source = "https://en.wikipedia.org/wiki/" + page[0].replace(" ", "_")
    if not people:
        overview = pages.get(f"{year} United States local elections")
        found = table_people(overview[1], name, info["state"]) if overview else None
        if found:
            people, source = found, "https://en.wikipedia.org/wiki/" + overview[0].replace(" ", "_")
    if not people:
        return None
    listing = us.Listing(complete=True, incumbent=(data.get("incumbents") or [None])[0], source=source)
    stated = confirmed_parties.get(data["fips"], {})
    for person in people:
        party = stated.get(person.name, {}).get("party") or party_of(person)
        if party == "NP":
            party = labels.get(us.fold(person.name), "NP")
        if party == "NP":                                   # the sitting mayor's own party is the one the city's file already sources
            party = data.get("parties", {}).get(person.name, "NP")
        listing.add(person.name, party)
    return listing


def sync(*, apply: bool = True, fetch=dc.fetch_articles, today: date | None = None, session_factory=SessionLocal, folder=DATA_DIR) -> list[str]:
    today = today or date.today()
    cities = [c for c in upcoming_cities(folder) if max(r["date"] for r in c["races"]) >= today.isoformat() or c["upcoming"].get("runoff", "") and c["upcoming"]["runoff"] >= today.isoformat()]
    if not cities:
        return []
    titles = [title for c in cities for title in titles_of(c)] + sorted({f"{year_of(c)} United States local elections" for c in cities})
    pages = fetch(titles)
    try:
        confirmed_parties = json.loads(PARTIES_FILE.read_text(encoding="utf-8"))["cities"]
    except (OSError, ValueError, KeyError):
        confirmed_parties = {}
    changes: list[str] = []
    for year in sorted({year_of(c) for c in cities}):
        listings = {}
        for data in cities:
            if year_of(data) != year:
                continue
            listing = listing_for(data, pages, confirmed_parties)
            if listing is not None:
                listings[(data["abbr"], OfficeType.GOVERNOR, "")] = listing
        us.add_confirmed(year, listings, entries=[e for e in us.confirmed_entries(year) if any(e["state"] == c["abbr"] for c in cities)])
        db = session_factory()
        db.info["election_year"] = year
        try:
            # From election day a ballot is what was voted on (and what the results feed completed it with): it is not rewritten.
            changes += us.write_races(db, year, listings, today + timedelta(days=1), us.earlier_photos(db))
            db.commit() if apply else db.rollback()
        finally:
            db.close()
    return changes


if __name__ == "__main__":
    for line in sync(apply="--apply" in sys.argv[1:]) or ["no changes"]:
        print(line)
    if "--apply" not in sys.argv[1:]:
        print("preview: nothing written (add --apply)")
