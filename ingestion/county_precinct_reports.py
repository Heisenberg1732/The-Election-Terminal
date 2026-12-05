"""County election offices' own precinct report PDFs -> the existing municipality maps (2026 general).

python -m ingestion.county_precinct_reports [--county FIPS] [--apply]

Dry-run is the default. Sources are listed in county_precinct_reports.json, one row per county report:
  {"county_fips", "county", "state", "layout", "official", "url", "page_url"}
Layouts:
  electionware  ES&S Electionware "Summary Results Report", one precinct per page (many Pennsylvania counties)
  lycoming      "Official Results by Precinct" with one line per choice (Lycoming County, PA)

A precinct report prints no county total of its own, so every file is checked three ways before anything is stored: each choice's
voting methods add up to its total, each contest's choices add up to the printed "Total Votes Cast" where the report prints it, and
the county's statewide vote must agree with the county result already held for that race. Votes are only ever added up by exact
municipality; a precinct that cannot be tied to one is never shared out (see municipal_county_import.municipal_rows).
"""
from __future__ import annotations

import argparse
import io
import json
import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import func

from app.models.election import OfficeType, ResultSnapshot
from ingestion import municipal_expansion as expansion
from ingestion.municipal_county_import import (CountyMunicipalities, candidate_columns, contest_scope, municipal_rows)

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "ingestion/county_precinct_reports.json"
CACHE = ROOT / "data/county_precinct_reports"
AUDIT = ROOT / "output/audits/county_precinct_reports"
ELECTION = date(2026, 11, 3)
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
PARTIES = ("DEM", "REP", "LIB", "GRN", "GRE", "IND", "INT", "CON", "CST", "FWD", "KEY", "WFP", "ASP", "PSL", "LBR", "NON", "D/R", "R/D")
NUMBER = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d+)$")
PERCENT = re.compile(r"^\d+(?:\.\d+)?%$")


def pennsylvania_scope(title):
    text = " ".join(title.lower().split())
    district = re.search(r"\b(\d+)(?:st|nd|rd|th)\b", text)
    number = district[1] if district else None
    if text.startswith("governor"):
        return OfficeType.GOVERNOR, None
    if "representative in congress" in text:
        return OfficeType.HOUSE, number
    if "senator in the general assembly" in text and number:
        return OfficeType.STATE_LEG_UPPER, number
    if "representative in the general assembly" in text and number:
        return OfficeType.STATE_LEG_LOWER, number
    return None


def choice_row(line):
    """('Name', 'DEM' or '', total) for one candidate line; None for anything else. The voting methods must add up to the total."""
    tokens = line.split()
    numbers = []
    while tokens and (NUMBER.match(tokens[-1]) or PERCENT.match(tokens[-1])):
        token = tokens.pop()
        if NUMBER.match(token):
            numbers.insert(0, int(token.replace(",", "")))
    if not tokens or not numbers:
        return None
    party = tokens.pop(0) if len(tokens) > 1 and tokens[0] in PARTIES else ""
    if len(numbers) > 1 and sum(numbers[1:]) != numbers[0]:
        raise ValueError(f"Voting methods do not add up to the total: {line!r}")
    return " ".join(tokens), party, numbers[0]


def assemble(precinct_contests):
    """{(precinct, title): [(name, party, write_in, votes)]} -> the contest shape municipal_rows reads."""
    contests = {}
    for (precinct, title), rows in precinct_contests.items():
        contest = contests.setdefault(title, {"title": title, "labels": [], "units": []})
        votes = Counter()
        for name, party, write_in, count in rows:
            key = ("Write-in", "", True) if write_in else (name, party, False)
            if key in votes and not write_in:
                raise ValueError(f"{name} appears twice in {precinct}, {title}")
            votes[key] += count
            if key not in contest["labels"]:
                contest["labels"].append(key)
        contest["units"].append((precinct, votes))
    built = []
    for contest in contests.values():
        vectors = [(precinct, [votes[key] for key in contest["labels"]]) for precinct, votes in contest["units"]]
        built.append({"title": contest["title"], "progress": 1.0, "precincts": vectors,
                      "choices": [{"name": name, "party": party, "write_in": write_in} for name, party, write_in in contest["labels"]],
                      "totals": [sum(v[i] for _, v in vectors) for i in range(len(contest["labels"]))]})
    return built


def parse_electionware(pages, county):
    """One precinct per page (a long ballot runs on to further pages, which repeat the precinct's name in the heading)."""
    # Counties head their pages "Berks County", "Washington", "ADAMS COUNTY, PENNSYLVANIA" or the vendor's own "Electionware County".
    heading = re.compile(rf"^November 3, 2026(?:\s+(?:{re.escape(county)}|Electionware)(?: County)?(?:, Pennsylvania|,)?)?$", re.I)
    footer = re.compile(r"^(Precinct (Summary|Report)\b.*\d{1,2}/\d{1,2}/\d{4}|Report generated)", re.I)
    found, closed, written = {}, set(), set()
    for text in pages:
        lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
        at = next((i for i, line in enumerate(lines) if heading.match(line)), None)
        above = " ".join(lines[:at or 0]).lower()
        if at is None or at + 1 >= len(lines) or "general" not in above or "primary" in above:
            raise ValueError("A page does not carry the expected November 3, 2026 county heading")
        precinct = lines[at + 1]
        title = None
        for i in range(at + 2, len(lines)):
            line = lines[i]
            if footer.match(line):
                title = None
            elif re.match(r"^Vote [Ff]or\b", line):
                title = lines[i - 1]
                if not pennsylvania_scope(title) and pennsylvania_scope(lines[i - 2] + " " + title):
                    title = lines[i - 2] + " " + title
                if not pennsylvania_scope(title):
                    title = None
                    continue
                # A long list of write-ins runs on to the next page, which prints the contest heading again before its total.
                found.setdefault((precinct, title), [])
            elif title is None:
                continue
            elif (precinct, title) in closed:
                # After "Total Votes Cast" only the ballot accounting may follow; more votes would be a second precinct of the same name.
                if line.startswith(("Write-In Totals", "Total Votes Cast")) or line.split()[0] in PARTIES:
                    raise ValueError(f"{title} is printed twice for {precinct}")
            elif line.startswith("Write-In Totals"):
                row = choice_row(line)
                found[(precinct, title)].append(("Write-in", "", True, row[2]))
                written.add((precinct, title))
            elif line.startswith("Total Votes Cast"):
                row = choice_row(line)
                listed = sum(r[3] for r in found[(precinct, title)])
                if listed != row[2]:
                    raise ValueError(f"{precinct}, {title}: choices add up to {listed}, the report prints {row[2]}")
                closed.add((precinct, title))
                title = None
            elif line.startswith(("Write-In:", "Not Assigned", "Overvotes", "Undervotes", "Contest Totals")):
                continue
            elif (precinct, title) in written or (i + 1 < len(lines) and re.match(r"^Vote [Ff]or\b", lines[i + 1])):
                # The write-in total ends the candidates. Some counties print no "Total Votes Cast", so the next contest's title comes straight after.
                continue
            elif re.search(r"\d$|%$", line):
                row = choice_row(line)
                # Column headings ("Election Day Mail") carry no figures; "Statistics" lines never follow "Vote For".
                if row:
                    found[(precinct, title)].append((row[0], row[1], False, row[2]))
    if not found:
        raise ValueError("No state or federal contest found")
    return assemble(found)


def parse_lycoming(pages):
    text = "\n".join(pages)
    if "November 3, 2026 General Election" not in text:
        raise ValueError("Unexpected election date or stage")
    reporting = re.search(r"(\d+) precincts reported out of (\d+) total", text)
    if not reporting or reporting[1] != reporting[2]:
        raise ValueError("The report does not show every precinct reporting")
    found, precinct, title, labels = {}, None, None, set()
    for raw in text.splitlines():
        line = " ".join(raw.split())
        place = re.match(r"^Precinct (?!Results)(.+)$", line)
        contest = re.match(r"^(.+?) \(Vote for \d+\), [\d,]+ registered voters", line)
        if contest:
            title = contest[1] if pennsylvania_scope(contest[1]) else None
            if title:
                found.setdefault((precinct, title), [])
            continue
        if place and "reported" not in line:
            precinct, title = place[1], None
            labels.add(precinct)
            continue
        if title is None:
            continue
        row = re.match(r"^(.+?) ([\d,]+) [\d.]+% ([\d,]+) ([\d,]+) ([\d,]+)$", line)
        if not row:
            continue
        name = row[1]
        votes, *methods = [int(v.replace(",", "")) for v in row.groups()[1:]]
        if sum(methods) != votes:
            raise ValueError(f"Voting methods do not add up to the total: {line!r}")
        if name == "Total":
            listed = sum(r[3] for r in found[(precinct, title)])
            if listed != votes:
                raise ValueError(f"{precinct}, {title}: choices add up to {listed}, the report prints {votes}")
            title = None
        else:
            found[(precinct, title)].append((name, "", name.lower().startswith("write-in"), votes))
    if len(labels) != int(reporting[1]):
        raise ValueError(f"Read {len(labels)} precincts, the report counts {reporting[1]}")
    return assemble(found)


REPORT_PARTIES = {"DEM", "REP", "LIB", "UST", "GRN", "WCP", "WC", "NLP", "CON", "WF", "WFP", "VA", "TP", "IND"}


def figures(line):
    """The words in front of a line's "votes percent" columns, and the votes per method with the total last."""
    tokens, numbers = line.split(), []
    while tokens and (NUMBER.match(tokens[-1]) or PERCENT.match(tokens[-1])):
        token = tokens.pop()
        if NUMBER.match(token):
            numbers.insert(0, int(token.replace(",", "")))
    if len(numbers) > 1 and sum(numbers[:-1]) != numbers[-1]:
        raise ValueError(f"Voting methods do not add up to the total: {line!r}")
    return tokens, numbers


def without_parties(tokens):
    found = []
    while tokens and tokens[-1].rstrip(",") in REPORT_PARTIES:
        found.insert(0, tokens.pop().rstrip(","))
    return tokens, found


def parse_results_report(pages, county, wrapped_names=False):
    """"Precinct Results Report": one precinct per page, each choice "Name Party votes pct ... total pct", total column last.

    Under a name the report prints either the running mate (nothing is taken from it) or, where a county's names wrap
    (`wrapped_names`), the rest of the candidate's own name.
    """
    place = re.compile(r"^(.+?) [\d,]+ of [\d,]+ registered voters = [\d.]+%$")
    heading = re.compile(r"^(.+?) (?:- Vote for not more than \d+|\(Vote for \w+\))$")
    found, opened, closed = {}, set(), set()
    for text in pages:
        lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
        at = next((i for i, line in enumerate(lines) if place.match(line)), None)
        above = " ".join(lines[:at or 0])
        if (at is None or f"{county} County" not in above or "11/3/2026" not in above
                or "General Election" not in above or "Primary" in above):
            raise ValueError("A page does not carry the expected November 3, 2026 county heading")
        precinct, title, last = place.match(lines[at])[1], None, None
        for line in lines[at + 1:]:
            contest = heading.match(line)
            if contest:
                name = contest[1].rstrip(" -")
                title, last = name if contest_scope(name) else None, None
                if title:
                    if (precinct, title) in closed:
                        raise ValueError(f"{title} is printed twice for {precinct}")
                    found.setdefault((precinct, title), [])
                    opened.add((precinct, title))
                continue
            if title is None or line.startswith(("Choice ", "Early Voting")):
                continue
            tokens, numbers = figures(line)
            if line.startswith("Cast Votes:"):
                listed = sum(row[3] for row in found[(precinct, title)])
                if not numbers or listed != numbers[-1]:
                    raise ValueError(f"{precinct}, {title}: choices add up to {listed}, the report prints {numbers[-1:]}")
                closed.add((precinct, title))
                title = None
            elif numbers and tokens:
                tokens, parties = without_parties(tokens)
                name = " ".join(tokens)
                write_in = name.endswith("(W)") or name.lower().startswith(("write-in", "unresolved write"))
                found[(precinct, title)].append([name, parties[0] if parties else "", write_in, numbers[-1]])
                last = found[(precinct, title)][-1]
            elif wrapped_names and last and not last[2]:
                rest, _ = without_parties(line.split())
                last[0] = " ".join([last[0], *rest])
    if not found:
        raise ValueError("No state or federal contest found")
    if opened - closed:
        precinct, title = sorted(opened - closed)[0]
        raise ValueError(f"{precinct}, {title}: the contest's total was not found")
    return assemble({key: [tuple(row) for row in rows] for key, rows in found.items()})


def parse_geography(pages, county):
    """"Statement of Votes Cast by Geography": precincts follow one another down the pages, each choice "Name votes pct% by-method..."."""
    first = pages[0] if pages else ""
    if "Statement of Votes Cast by Geography" not in first or "Nov 03, 2026" not in first or "Gen" not in first:
        raise ValueError("Unexpected election date or stage")
    reporting = re.search(r"(\d+) precincts reported out of (\d+) total", first)
    if not reporting or reporting[1] != reporting[2]:
        raise ValueError("The report does not show every precinct reporting")
    found, closed, labels, precinct, title = {}, set(), set(), None, None
    for text in pages:
        lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
        start = next((i for i, line in enumerate(lines) if line.startswith("Choice Votes Vote %")), None)
        if start is None:
            raise ValueError("A page does not carry the expected column heading")
        for line in lines[start + 1:]:
            place = re.match(r"^Precinct (.+)$", line)
            contest = re.match(r"^(.+?) \(Vote for \d+\)$", line)
            if line == "All Precincts":                                              # the county's own totals follow the last precinct
                precinct, title = None, None
            elif place:
                precinct, title = place[1], None
                labels.add(precinct)
            elif contest:
                title = contest[1] if precinct and pennsylvania_scope(contest[1]) else None
                if title:
                    if (precinct, title) in closed:
                        raise ValueError(f"{title} is printed twice for {precinct}")
                    found.setdefault((precinct, title), [])
            elif title:
                row = re.match(r"^(.+?) ([\d,]+) [\d.]+%((?: [\d,]+)+)$", line)
                if not row:
                    continue
                votes = int(row[2].replace(",", ""))
                if sum(int(v.replace(",", "")) for v in row[3].split()) != votes:
                    raise ValueError(f"Voting methods do not add up to the total: {line!r}")
                if row[1] == "Total":
                    listed = sum(r[3] for r in found[(precinct, title)])
                    if listed != votes:
                        raise ValueError(f"{precinct}, {title}: choices add up to {listed}, the report prints {votes}")
                    closed.add((precinct, title))
                    title = None
                else:
                    found[(precinct, title)].append((row[1], "", row[1].lower().startswith("write-in"), votes))
    if len(labels) != int(reporting[1]):
        raise ValueError(f"Read {len(labels)} precincts, the report counts {reporting[1]}")
    if set(found) - closed:
        raise ValueError(f"A contest's total was not found: {sorted(set(found) - closed)[0]}")
    return assemble(found)


def text_positions(data):
    """Each page as [(x0, y0, x1, y1, sideways, text)], for reports whose column headings are printed sideways."""
    import pymupdf
    pages = []
    with pymupdf.open(stream=data, filetype="pdf") as book:
        for page in book:
            lines = []
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    text = " ".join("".join(span["text"] for span in line["spans"]).split())
                    if text:
                        lines.append((*line["bbox"], round(line["dir"][0]) != 1, text))
            pages.append(lines)
    return pages


def parse_matrix(pages, county):
    """A "Statement of Votes Cast" grid: precincts down the side, one column per choice, a contest running over several pages.

    Every row must fill every column of its page, and its choices and write-ins must add up to the "Total Votes" column.
    """
    first = " ".join(line[5] for line in pages[0]) if pages else ""
    if "November 03, 2026" not in first or "General Election" not in first or f"{county} County" not in first:
        raise ValueError("Unexpected county, election date or stage")
    tables, printed, title = {}, {}, None
    for page in pages:
        titles = [m[1].strip() for line in page if not line[4] and line[1] < 110 and (m := re.match(r"^(.+?) \(Vote for ?\d+\)", line[5]))]
        if len(titles) > 1:
            raise ValueError(f"Two contests begin on one page: {titles}")
        if titles:
            title = titles[0] if pennsylvania_scope(titles[0]) else None
        if title is None:
            continue
        # A page may hold two grids side by side, each starting with its own "Precinct" column.
        grids = sorted((line[0], line[1]) for line in page if not line[4] and line[5] == "Precinct")
        for (left, top), right in zip(grids, [x for x, _ in grids[1:]] + [float("inf")]):
            inside = [line for line in page if left - 3 <= line[0] < right - 3]
            columns, edge = [], None
            for x0, _, x1, _, _, text in sorted((line for line in inside if line[4]), key=lambda line: line[0]):
                if edge is None or x0 - edge > 8:                        # the lines of one heading stand close together
                    columns.append(text)
                else:
                    columns[-1] += " " + text
                edge = x1
            if not columns:
                continue
            table = tables.setdefault(title, {})
            names = []
            for line in sorted((l for l in inside if not l[4] and l[0] < left + 10 and l[1] > top + 5), key=lambda l: l[1]):
                if names and line[1] - names[-1][1][-1] < 13:           # a long precinct name wraps; its figures sit between the two lines
                    names[-1][0].append(line[5])
                    names[-1][1].append(line[1])
                else:
                    names.append(([line[5]], [line[1]]))
            for words, tops in names:
                label = " ".join(words)
                total = label == f"{county} County - Total"
                if not total and re.search(r"\bCounty\b|\bTotal\b|^Page\b|^Cumulative$", label):
                    continue
                cells = sorted((line for line in inside if not line[4] and line[0] > left + 80 and min(tops) - 4 < line[1] < max(tops) + 4), key=lambda line: line[0])
                if len(cells) != len(columns):
                    raise ValueError(f"{title}, {label}: {len(cells)} figures under {len(columns)} headings")
                row = (printed.setdefault(title, {}) if total else table.setdefault(label, {}))
                for column, cell in zip(columns, cells):
                    if not NUMBER.match(cell[5]):
                        raise ValueError(f"{title}, {label}: a figure is withheld or unreadable ({cell[5]!r})")
                    value = int(cell[5].replace(",", ""))
                    if row.setdefault(column, value) != value:
                        raise ValueError(f"{title}, {label}: two different figures for {column}")
    found = {}
    for title, table in tables.items():
        everything = {column for row in table.values() for column in row}
        short = [column for column in everything if column not in printed.get(title, {}) or sum(row.get(column, 0) for row in table.values()) != printed[title][column]]
        if short:                                                             # the county's own total row proves that no precinct was missed
            raise ValueError(f"{title}: the precincts do not add up to the county total for {sorted(short)[0]}")
        for label, row in table.items():
            if set(row) != everything or "Total Votes" not in row:
                raise ValueError(f"{title}, {label}: columns are missing")
            choices = []
            for column, votes in row.items():
                # The report's "Total Votes" leaves its unresolved write-ins out.
                if column in ("Times Cast", "Registered Voters", "Total Votes", "Unresolved Write-In"):
                    continue
                named = re.match(r"^(.+?) \(([A-Z/]+)\)$", column)
                if named:
                    choices.append((named[1].split(" AND ")[0], named[2], False, votes))
                else:
                    choices.append((column, "", True, votes))
            listed = sum(c[3] for c in choices)
            if listed != row["Total Votes"]:
                raise ValueError(f"{label}, {title}: choices add up to {listed}, the report prints {row['Total Votes']}")
            found[(label, title)] = choices
    if not found:
        raise ValueError("No state or federal contest found")
    return assemble(found)


def spelled_out(label):
    """A report's own abbreviations written as the Census writes them ("N Annville Twp 2" -> "North Annville Township 2")."""
    label = re.sub(r",\s*(?:Precinct|Pct)\b.*$|\s*-\s*(?:ABS|SF)$", "", label)                    # precinct number, absentee or federal-only ballots
    label = re.sub(r"\s*#\s*\d+$", "", label)                                                    # "Indian Lake #1"
    label = re.sub(r"\s+\d+-\d+$", "", label)                                                      # ward and precinct ("Lansdale 1-1")
    label = label.split("_")[0]                                                                  # "Municipality_polling place"
    label = re.sub(r"^(?:\d{2,}[A-Z]?(?:-\d+)?|\d+) +(?=[A-Za-z])", "", label)                    # the report's own precinct number in front
    label = re.sub(r"\s+[A-Z]\s+\d+$", "", label)                                                # district letter and number ("PETERS A 1")
    label = re.sub(r"\s+(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth) ward\b.*$", "", label, flags=re.I)
    label = re.sub(r"\bTws?p\b\.?", "Township", label, flags=re.I)
    label = re.sub(r"^(.*?\bTownship\b).*$", r"\1", label, flags=re.I)                         # what follows names the township's precinct
    label = re.sub(r"\bBoro?\b\.?", "Borough", label, flags=re.I)
    return re.sub(r"^([NSEW])\.? (?=[A-Za-z]{3})", lambda m: {"N": "North ", "S": "South ", "E": "East ", "W": "West "}[m[1].upper()], label)


QUALIFIER = re.compile(r"\s+(?:north(?:east|west)?|south(?:east|west)?|east|west|middle|central|upper|lower|proper|annex|1st|2nd|3rd|\d+th|i{1,3}|iv|\d+[a-z]?)$", re.I)


class ReportMunicipalities(CountyMunicipalities):
    """Precinct names as county reports print them.

    "SOUTHAMPTON UPPER 2" is a part of Southampton Township: trailing compass/position words and numbers are set aside, and the
    rest must then be exactly one municipality of the county. Where the county also has a municipality that the words set aside
    would name ("HANOVER WEST" where West Hanover exists), that is accepted only if the same report writes the other one out the
    usual way ("NORTH CORNWALL ..." beside "CORNWALL NORTH"). A county's own source row may spell out the few names that need
    its evidence ("precincts": {label: municipality id}, with "precincts_evidence").
    """

    def __init__(self, state, source, labels=()):
        super().__init__(state)
        self.county, self.named = source["county_fips"], source.get("precincts", {})
        self.labels = {" ".join(spelled_out(label).lower().split()) for label in labels}
        if self.named and not source.get("precincts_evidence"):
            raise ValueError("A precinct table needs its evidence")
        if any(self.features[gid]["properties"]["county_fips"] != self.county for gid in self.named.values()):
            raise ValueError("A precinct table points outside its county")

    def resolve(self, county, name, kind=None):
        if name in self.named:
            return self.named[name]
        found = super().resolve(county, spelled_out(name), kind)
        if found:
            return found
        bare, removed = " ".join(spelled_out(name).lower().split()), []
        while (match := QUALIFIER.search(bare)):
            removed.append(match[0].strip())
            bare = bare[:match.start()]
        words = [w for w in removed if not w[0].isdigit() and w not in {"annex", "proper"}]
        if not removed:
            return None
        plain = " ".join(t for t in bare.split() if t not in expansion.TYPE_WORDS)
        known = {text for _, text, _ in self.items[county]}
        if any(f"{word} {plain}" in known and not any(l.startswith(f"{word} {plain}") for l in self.labels) for word in words):
            return None
        return super().resolve(county, bare, kind)


def full_names(race_pool, scope, choices):
    """A ticket printed by surnames only ("SHAPIRO / DAVIS") is written out when exactly one candidate of that office has the surname."""
    office, district = scope
    named = []
    for choice in choices:
        choice = {**choice, "name": re.sub(r"(?<=\w)['’](?=\w)", "", choice["name"])}                # "O'NEAL" is held as "Oneal"
        first = choice["name"].split("/")[0].strip()
        if not choice["write_in"] and len(expansion.person(first)) == 1:
            matches = {c.name for race in race_pool if race.office.type == office and race.election_type.value == "GENERAL"
                       and (district is None or expansion.district_key(race.office.district) == district)
                       for c in race.candidates if not c.withdrawn and expansion.person(c.name)[-1:] == expansion.person(first)}
            if len(matches) == 1:
                choice = {**choice, "name": matches.pop()}
        named.append(choice)
    return named


def county_vote(db, race_id, county):
    """The county's vote for each candidate already held for this race: the newest figure per candidate."""
    newest = db.query(ResultSnapshot.candidate_id, func.max(ResultSnapshot.id)).filter(
        ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips == county).group_by(ResultSnapshot.candidate_id).all()
    ids = [row[1] for row in newest]
    return {s.candidate_id: s.votes for s in db.query(ResultSnapshot).filter(ResultSnapshot.id.in_(ids))} if ids else {}


def agreement(held, columns, totals):
    """This report's county vote for the listed candidates as a share of the county result already held; None without one."""
    mine = sum(sum(totals[i] for i in indices) for cid, indices in columns.items() if cid in held)
    theirs = sum(held[cid] or 0 for cid in columns if cid in held)
    return mine / theirs if theirs else None


def read_pages(source):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f'{source["county_fips"]}.pdf'
    note = path.with_suffix(".url")
    if not path.exists() or not note.exists() or note.read_text(encoding="utf-8") != source["url"]:
        response = httpx.get(source["url"], follow_redirects=True, timeout=120, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        if not response.content.startswith(b"%PDF"):
            raise ValueError("Expected a PDF report")
        staged = path.with_suffix(".tmp")
        staged.write_bytes(response.content)
        staged.replace(path)
        note.write_text(source["url"], encoding="utf-8")
    if source["layout"] == "matrix":
        return text_positions(path.read_bytes())
    import pdfplumber
    with pdfplumber.open(io.BytesIO(path.read_bytes())) as book:
        pages = []
        for page in book.pages:
            pages.append(page.extract_text() or "")
            page.flush_cache()
    return pages


def parse(source, pages):
    if source["layout"] == "electionware":
        return parse_electionware(pages, source["county"])
    if source["layout"] == "lycoming":
        return parse_lycoming(pages)
    if source["layout"] == "geography":
        return parse_geography(pages, source["county"])
    if source["layout"] == "matrix":
        return parse_matrix(pages, source["county"])
    if source["layout"] == "results-report":
        return parse_results_report(pages, source["county"], source.get("wrapped_names", False))
    raise ValueError(f'Unknown layout {source["layout"]}')


def county_rows(db, source, contests):
    county = source["county_fips"]
    matcher = expansion.RaceMatcher(db, county[:2], ELECTION)
    geography = ReportMunicipalities(county[:2], source, {label for c in contests for label, _ in c["precincts"]})
    kind = "official" if source.get("official") else "unofficial"
    name = f'{source["state"]} {source["county"]} 2026 general {kind} precinct report'
    rows, details, claimed, checks = [], [], set(), []
    for contest in contests:
        scope = (contest_scope if source["layout"] == "results-report" else pennsylvania_scope)(contest["title"])
        race, columns = candidate_columns(matcher, scope, "GENERAL", full_names(matcher.races, scope, contest["choices"]))
        if not race:
            details.append({"title": contest["title"], "status": "unmatched_race", "choices": [c["name"] for c in contest["choices"]]})
            continue
        if race.id in claimed:
            raise ValueError(f"Two contests of the report match race {race.id}")
        claimed.add(race.id)
        ratio = agreement(county_vote(db, race.id, county), columns, contest["totals"])
        if ratio is not None and scope[0] == OfficeType.GOVERNOR:
            checks.append(ratio)
        if ratio is not None and not 0.9 <= ratio <= 1.15:
            details.append({"title": contest["title"], "race_id": race.id, "status": "disagrees_with_county_result", "ratio": round(ratio, 4)})
            continue
        added, detail = municipal_rows(race.id, columns, contest, geography, county, name, source["page_url"])
        rows.extend(added)
        details.append({"title": contest["title"], "race_id": race.id, "county_agreement": None if ratio is None else round(ratio, 4), **detail})
    # The statewide contest is the proof the file is whole and belongs here.
    if not checks:
        raise ValueError("The Governor vote could not be compared with a county result already held")
    if not all(0.97 <= r <= 1.08 for r in checks):
        raise ValueError(f"The report's Governor vote is {checks[0]:.3f} of the county result held; not stored")
    return rows, details


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--county", action="append")
    args = parser.parse_args(argv)
    sources = [s for s in json.loads(SOURCES.read_text(encoding="utf-8")) if not args.county or s["county_fips"] in args.county]
    if not sources:
        parser.error("No configured counties selected")
    from app.db import SessionLocal
    reports = []
    for source in sources:
        report = {**source}
        try:
            contests = parse(source, read_pages(source))
            with SessionLocal() as db:
                rows, report["contests"] = county_rows(db, source, contests)
                expansion.load_verified(db, rows, report, args.apply)
            shaded = len({r["geoid"] for r in rows})
            print(source["county"], shaded, "municipalities,", report["loader"]["loaded"], "rows", flush=True)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            report["error"] = str(exc)[:400]
            print(source["county"], "NOT LOADED:", report["error"], flush=True)
        reports.append(report)
    AUDIT.mkdir(parents=True, exist_ok=True)
    label = "-".join(args.county or ["all"])[:60]
    path = AUDIT / f'{label}_{"applied" if args.apply else "dry_run"}.json'
    path.write_text(json.dumps({"checked_at": datetime.now(timezone.utc).isoformat(), "sources": reports}, indent=1), encoding="utf-8")
    print("Report", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
