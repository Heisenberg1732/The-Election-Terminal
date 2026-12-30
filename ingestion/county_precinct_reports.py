"""County election offices' own precinct reports -> the existing municipality maps (2026 general).

python -m ingestion.county_precinct_reports [--county FIPS] [--apply]

Dry-run is the default. Sources are listed in county_precinct_reports.json, one row per county report:
  {"county_fips", "county", "state", "layout", "official", "url", "page_url"}
Layouts:
  electionware  ES&S Electionware "Summary Results Report", one precinct per page (many Pennsylvania counties)
  lycoming      "Official Results by Precinct" with one line per choice (Lycoming County, PA)
  precinct-detail  "Precinct Detail Report": each contest prints "Total Votes N", then "Total" and the voting methods (Tazewell County, IL)
  detail-pages  the same contest rows, one precinct named under each page's "Page n/m" line (Susquehanna County, PA)
  precinct-sheets  a spreadsheet with one sheet per contest, precincts down the side and a "Total:" row (Erie County, PA)
  clarity-detail  the county's Clarity results site's "detail XML" download (Cambria and Crawford, PA; Hamilton, OH)
  column-blocks  a spreadsheet of blocks: contest title, a row of precinct names ending "Totals", one row per choice (Forest County, PA)
  scan-*         a report published only as a scan, read from recognised words saved beside it (see county_scan_reports)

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
import zipfile
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import func

from app.models.election import OfficeType, ResultSnapshot
from ingestion import county_scan_reports, municipal_expansion as expansion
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
    if re.search(r"representative in [cg]ongress", text) or re.match(r"rep(?: in)? congress\b", text):   # one county prints "GONGRESS"
        return OfficeType.HOUSE, number
    # Some counties shorten the titles ("REP IN GEN ASSEM 68TH DISTRICT", "SENATOR 30TH DISTRICT") or leave the district off.
    if "senator in the general assembly" in text or re.fullmatch(r"senator \d+(?:st|nd|rd|th) district", text):
        return OfficeType.STATE_LEG_UPPER, number
    if re.match(r"rep(?:resentative)?(?: in)?(?: the)? gen(?:eral)? assem", text) or re.fullmatch(r"representative \d+(?:st|nd|rd|th) district", text):
        return OfficeType.STATE_LEG_LOWER, number
    return None


def ohio_scope(title):
    """Ohio's Clarity headings: "For Representative to Congress (1st District)", "For Auditor of State"."""
    text = " ".join(re.sub(r"[()]", " ", title).split())
    text = re.sub(r"^For ", "", text)
    congress = re.match(r"Representative to Congress (\d+)(?:st|nd|rd|th) District", text)
    if congress:
        return OfficeType.HOUSE, congress[1]
    if text.startswith("U.S. Senator"):
        return OfficeType.SENATE, None
    if text == "Auditor of State":
        return OfficeType.OTHER_STATEWIDE, None                       # told apart from the Treasurer by its candidates
    return contest_scope(text)


SCOPES = {"PA": pennsylvania_scope, "OH": ohio_scope}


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
    heading = re.compile(rf"^November 3(?:rd)?,? 2026(?:\s+(?:{re.escape(county)}|Electionware)(?: County)?(?:, (?:Pennsylvania|PA)|,)?)?$", re.I)
    footer = re.compile(r"^(Precinct (Summary|Report)\b.*\d{1,2}/\d{1,2}/\d{4}|Report generated)", re.I)
    found, closed, written = {}, set(), set()
    for text in pages:
        lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
        if any(line.startswith("Election Summary - ") for line in lines):             # the county's own totals, printed before the precincts
            continue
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


def detail_scope(title):
    """The contest headings of a "Precinct Detail Report" ("CONGRESSIONAL 17TH DISTRICT REPRESENTATIVE", "STATE SENATE 44TH DISTRICT")."""
    text = " ".join(title.lower().split())
    for pattern, office in ((r"^congressional (\d+)(?:st|nd|rd|th) district representative$", OfficeType.HOUSE),
                            (r"^state senate (\d+)(?:st|nd|rd|th) district$", OfficeType.STATE_LEG_UPPER),
                            (r"^state representative (\d+)(?:st|nd|rd|th) district$", OfficeType.STATE_LEG_LOWER)):
        found = re.match(pattern, text)
        if found:
            return office, found[1]
    if text.startswith("state governor"):
        return OfficeType.GOVERNOR, None
    if text in {"united states senator", "state attorney general", "state secretary of state", "state comptroller", "state treasurer"}:
        return contest_scope(title)
    return None


def detail_contests(precinct, body, scope, found, closed):
    """The contests of one page of a "Precinct Detail Report", each checked against its voting methods and printed total."""
    method_row = re.compile(r"^(.*?) ((?:\d[\d,]* )+\d[\d,]*)$")
    i = 0
    while i < len(body):
        if not re.match(r"^Vote For \d+$", body[i]):
            i += 1
            continue
        title = body[i - 1]
        i += 1
        if not scope(title):
            continue
        total = re.match(r"^Total Votes ([\d,]+)$", body[i])
        if not total or not body[i + 1].startswith("Total "):
            raise ValueError(f"{precinct}, {title}: the contest's total was not found")
        if (precinct, title) in closed:
            raise ValueError(f"{title} is printed twice for {precinct}")
        methods, rows = len(body[i + 1].split()), []
        i += 2
        while i < len(body) and not (i + 1 < len(body) and body[i + 1].startswith("Vote For ")):
            line = body[i]
            row = method_row.match(line)
            if row:
                numbers = [int(v.replace(",", "")) for v in row[2].split()]
                if len(numbers) != methods or sum(numbers[1:]) != numbers[0]:
                    raise ValueError(f"Voting methods do not add up to the total: {line!r}")
                rows.append([row[1], numbers[0]])
            elif rows:
                rows[-1][0] += " " + line
            i += 1
        listed = []
        for name, votes in rows:
            if name.startswith(("Undervote", "Overvote")):
                continue
            tags = re.findall(r"\(([A-Z ]{1,6})\)", name)
            party = tags[-1].replace(" ", "") if tags else ""
            person = re.sub(r"\s*\(.*$", "", name.lstrip("(")).split("/")[0].strip()      # "(JB Pritzker (Christian Mitchell (D EM)" is Pritzker's ticket
            write_in = party == "WI" or person == "Write-in"
            listed.append((person, "" if write_in else party, write_in, votes))
        if sum(r[3] for r in listed) != int(total[1].replace(",", "")):
            raise ValueError(f"{precinct}, {title}: choices add up to {sum(r[3] for r in listed)}, the report prints {total[1]}")
        found[(precinct, title)] = listed
        closed.add((precinct, title))


def parse_precinct_detail(pages, county):
    """One precinct over several pages; a long name or a party tag runs on to the line below its figures."""
    found, closed = {}, set()
    for text in pages:
        lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
        at = next((i for i, line in enumerate(lines) if line.startswith("November 3, 2026 General Election")), None)
        above = " ".join(lines[:at or 0]).upper()
        if at is None or f"{county.upper()} COUNTY" not in above or "PRECINCT DETAIL REPORT" not in above or "PRIMARY" in above:
            raise ValueError("A page does not carry the expected November 3, 2026 county heading")
        detail_contests(lines[at + 1], lines[at + 2:], detail_scope, found, closed)
    if not found:
        raise ValueError("No state or federal contest found")
    return assemble(found)


def parse_detail_pages(pages, county):
    """One precinct per few pages, named on the line under "... Page n/m". A certification sheet without contests may lead."""
    found, closed = {}, set()
    for text in pages:
        lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
        at = next((i for i, line in enumerate(lines) if re.search(r"\bPage \d+/\d+$", line)), None)
        above = " ".join(lines[:at or 0]).upper()
        if at is None or not all(word in above for word in ("PRECINCT DETAIL REPORT", f"{county.upper()} COUNTY", "GENERAL ELECTION", "NOVEMBER 3, 2026")) or "PRIMARY" in above:
            if any(line.startswith("Vote For ") for line in lines):
                raise ValueError("A page does not carry the expected November 3, 2026 county heading")
            continue
        stray = re.match(r"^Election Day Results (.+?) Page \d+/\d+$", lines[at])         # a name's first word can be set on the line above
        precinct = f"{stray[1]} {lines[at + 1]}" if stray else lines[at + 1]
        detail_contests(precinct, lines[at + 2:], pennsylvania_scope, found, closed)
    if not found:
        raise ValueError("No state or federal contest found")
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


def parse_matrix(pages, county, scope=None):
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
            title = titles[0] if (scope or pennsylvania_scope)(titles[0]) else None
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
            for line in sorted((l for l in inside if not l[4] and (l[0] < left + 10 or l[5].endswith("County - Total")) and l[1] > top + 5), key=lambda l: l[1]):
                if names and line[1] - names[-1][1][-1] < 13:           # a long precinct name wraps; its figures sit between the two lines
                    names[-1][0].append(line[5])
                    names[-1][1].append(line[1])
                else:
                    names.append(([line[5]], [line[1]]))
            for words, tops in names:
                label = " ".join(words)
                total = label in (f"{county} County - Total", f"{county} County Michigan - Total", f"{county} County Michigan -")
                if not total and re.search(r"\bCounty\b|\bTotal\b|^Page\b|^Cumulative$", label):
                    continue
                def row_at(low, high):
                    return sorted((line for line in inside if not line[4] and line[0] > left + 80 and low < line[1] < high), key=lambda line: line[0])
                cells = row_at(min(tops) - 4, max(tops) + 7)
                if not cells:
                    # A precinct split by voting method: its own figures are on the "Total" line under its name.
                    under = sorted(line[1] for line in inside if not line[4] and line[5] == "Total" and line[0] < left + 100 and top < line[1]
                                   and max(tops) < line[1] < max(tops) + 80)
                    if under:
                        cells = [line for line in row_at(under[0] - 4, under[0] + 4) if line[5] != "Total"]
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
                    # A yes/no or non-partisan column carries no party code; only a column that says so is a write-in.
                    choices.append((column, "", "write" in column.lower(), votes))
            listed = sum(c[3] for c in choices)
            if listed != row["Total Votes"]:
                raise ValueError(f"{label}, {title}: choices add up to {listed}, the report prints {row['Total Votes']}")
            found[(label, title)] = choices
    if not found:
        raise ValueError("No state or federal contest found")
    return assemble(found)


def parse_column_blocks(sheets, county):
    """A contest title, a row of precinct names ending in "Totals", one row per choice until a blank row (Forest County, PA).

    A choice reads "Josh Shapiro, Austin Davis (D)" or "Ray Bilger (Democratic)"; each row must add up to its own total.
    """
    rows = [tuple(row) for sheet in sheets for row in sheet]
    heading = " ".join(str(row[0]) for row in rows[:3] if row and row[0])
    if f"{county} County" not in heading or "2026 General Election" not in heading:
        raise ValueError("Unexpected county, election or stage")
    parties = {"d": "DEM", "democratic": "DEM", "r": "REP", "republican": "REP", "lib": "LIB", "libertarian": "LIB"}
    built = []
    for at in range(len(rows) - 1):
        title, header = str(rows[at][0] or "").strip(), rows[at + 1]
        if not title or header[0] not in (None, "") or "Totals" not in header:
            continue
        end = header.index("Totals")
        precincts, choices, votes = [str(name).strip() for name in header[1:end]], [], []
        for row in rows[at + 2:]:
            label = str(row[0] or "").strip()
            if not label:
                break
            figures_ = [int(value) for value in row[1:end + 1]]
            if sum(figures_[:-1]) != figures_[-1]:
                raise ValueError(f"{title}, {label}: the precincts do not add up to the total")
            coded = re.match(r"^(.*?)\s*\(([A-Za-z]+)\)$", label)
            name, party = (coded[1].split(",")[0].strip(), parties.get(coded[2].lower(), "")) if coded else (label, "")
            choices.append({"name": name, "party": party, "write_in": label.upper() == "SCATTERED"})
            votes.append(figures_[:-1])
        built.append({"title": title, "progress": 1.0, "choices": choices, "totals": [sum(row) for row in votes],
                      "precincts": [(name, [row[i] for row in votes]) for i, name in enumerate(precincts)]})
    if not built:
        raise ValueError("No contest block found")
    return built


def parse_precinct_sheets(sheets):
    """One sheet per contest: title, names (each over its voting methods and total), headings, precincts, "Total:".

    Only the columns up to "Write-in" are read: the names printed after it break that figure down. Every column read must
    add up to the sheet's own total row, so no precinct can be missing.
    """
    contests = []
    for rows in sheets:
        title = str(rows[0][0] or "").strip() if rows and rows[0] else ""
        title = re.sub(r"\s*\(\s*\d+\s*\)$", "", title.replace("\ufffd", " ").replace("\u2013", " "))
        if not pennsylvania_scope(title):
            continue
        names, heading = rows[1], rows[2]
        if str(heading[0]).strip() != "Precinct":
            raise ValueError(f"{title}: unexpected column headings")
        columns = []
        for at, name in enumerate(names):
            if name in (None, ""):
                continue
            end = next((j for j in range(at, len(heading)) if heading[j] == "Total Votes"), None)
            if end is None:
                raise ValueError(f"{title}: no total column for {name}")
            columns.append((str(name).strip(), at, end))
            if str(name).strip() == "Write-in":
                break
        if not columns or columns[-1][0] != "Write-in":
            raise ValueError(f"{title}: the write-in column was not found")
        found, total = {}, None
        for row in rows[3:]:
            label = str(row[0] or "").strip()
            if not label:
                continue
            votes = []
            for name, at, end in columns:
                figures = [int(row[j]) for j in range(at, end + 1)]
                if sum(figures[:-1]) != figures[-1]:
                    raise ValueError(f"{title}, {label}, {name}: voting methods do not add up to the total")
                votes.append(figures[-1])
            if label == "Total:":
                total = votes
                break
            if label in found:
                raise ValueError(f"{label} appears twice under {title}")
            found[label] = votes
        if total != [sum(v[i] for v in found.values()) for i in range(len(columns))]:
            raise ValueError(f"{title}: the precincts do not add up to the county total")
        for label, votes in found.items():
            contests.append(((label, title), [(name, "", name == "Write-in", count) for (name, _, _), count in zip(columns, votes)]))
    if not contests:
        raise ValueError("No state or federal contest found")
    return assemble(dict(contests))


def parse_clarity_detail(xml, county, scope=pennsylvania_scope):
    """Clarity's detail XML: contest -> choice -> voting method -> precinct. Every level must add up to the one above it."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml)
    if root.findtext("ElectionDate") != "11/3/2026" or "General" not in (root.findtext("ElectionName") or "") or root.findtext("Region") != county:
        raise ValueError("Unexpected county, election date or stage")
    found = {}
    for contest in root.findall("Contest"):
        title = contest.get("text")
        if not scope(title):
            continue
        for choice in contest.findall("Choice"):
            first, _, rest = choice.get("text").partition(" ")
            name, party = rest if first in PARTIES else choice.get("text"), choice.get("party", "")     # "DEM JOSH SHAPIRO"
            by_precinct = Counter()
            for method in choice.findall("VoteType"):
                cells = {p.get("name"): int(p.get("votes")) for p in method.findall("Precinct")}
                if sum(cells.values()) != int(method.get("votes")):
                    raise ValueError(f"{title}, {name}: the precincts do not add up to the county total")
                by_precinct.update(cells)                                                  # keeps precincts with no votes
            if sum(by_precinct.values()) != int(choice.get("totalVotes")):
                raise ValueError(f"{title}, {name}: voting methods do not add up to the total")
            write_in = not party or name.lower().startswith("write-in")                   # only printed candidates carry a party
            for precinct, votes in by_precinct.items():
                found.setdefault((precinct, title), []).append((name, "" if write_in else party, write_in, votes))
    if not found:
        raise ValueError("No state or federal contest found")
    return assemble(found)


def spelled_out(label):
    """A report's own abbreviations written as the Census writes them ("N Annville Twp 2" -> "North Annville Township 2")."""
    label = re.sub(r",\s*(?:Precinct|Pct)\b.*$|\s*-\s*(?:ABS|SF)$", "", label)                    # precinct number, absentee or federal-only ballots
    label = re.sub(r"\s*#\s*\d+$", "", label)                                                    # "Indian Lake #1"
    label = re.sub(r"\s+\d+-\d+$", "", label)                                                      # ward and precinct ("Lansdale 1-1")
    label = re.sub(r"\s+DIV\s+\d+$", "", label, flags=re.I)                                        # division of a ward ("ALTOONA 10 DIV 2")
    label = re.sub(r"(?:\s+(?:WARD|DISTRICT)\s+\d+)+$", "", label, flags=re.I)                       # "ERIE WARD 01 DISTRICT 03"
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
        self.patterns = source.get("precinct_patterns", [])
        self.labels = {" ".join(spelled_out(label).lower().split()) for label in labels}
        if (self.named or self.patterns) and not source.get("precincts_evidence"):
            raise ValueError("A precinct table needs its evidence")
        if any(self.features[gid]["properties"]["county_fips"] != self.county for gid in [*self.named.values(), *(g for _, g in self.patterns)]):
            raise ValueError("A precinct table points outside its county")

    def resolve(self, county, name, kind=None):
        if name in self.named:
            return self.named[name]
        for pattern, geoid in self.patterns:                             # reports that print a short code for the municipality
            if re.fullmatch(pattern, name):
                return geoid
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


def respaced(race_pool, scope, choices):
    """Recognised text splits words ("Jul iana Stratton"): a choice whose letters are exactly one candidate's of that office takes that name."""
    office = scope[0]
    held: dict[str, set] = {}
    for race in race_pool:
        if race.office.type == office and race.election_type.value == "GENERAL":
            for candidate in race.candidates:
                if not candidate.withdrawn:
                    held.setdefault(county_scan_reports.letters(candidate.name), set()).add(candidate.name)
    out = []
    for choice in choices:
        names = held.get(county_scan_reports.letters(choice["name"]), set())
        out.append({**choice, "name": min(names)} if names else choice)
    return out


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
    if source["layout"] in county_scan_reports.LAYOUTS:
        words = CACHE / f'{source["county_fips"]}.ocr.json'
        if not words.exists():
            raise ValueError(f"The recognised words of the scan are missing: {words.name}")
        return json.loads(words.read_text(encoding="utf-8"))
    sheets = source["layout"] in ("precinct-sheets", "column-blocks")
    clarity = source["layout"] == "clarity-detail"
    path = CACHE / f'{source["county_fips"]}.{"xlsx" if sheets else "zip" if clarity else "pdf"}'
    note = path.with_suffix(".url")
    # "by_hand": a report only a person can download (saved as the cache file), never fetched from here.
    if source.get("by_hand"):
        if not path.exists():
            raise ValueError(f'Save the report from {source["page_url"]} as {path.name} first')
    elif not path.exists() or not note.exists() or note.read_text(encoding="utf-8") != source["url"]:
        response = httpx.get(source["url"], follow_redirects=True, timeout=120, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        if not response.content.startswith(b"PK" if sheets or clarity else b"%PDF"):
            raise ValueError("Expected a spreadsheet" if sheets else "Expected a zip file" if clarity else "Expected a PDF report")
        staged = path.with_suffix(".tmp")
        staged.write_bytes(response.content)
        staged.replace(path)
        note.write_text(source["url"], encoding="utf-8")
    if clarity:
        with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as archive:
            return [archive.read("detail.xml")]
    if sheets:
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(path.read_bytes()), read_only=True, data_only=True)
        return [list(book[name].iter_rows(values_only=True)) for name in book.sheetnames]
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
    if source["layout"] == "precinct-detail":
        return parse_precinct_detail(pages, source["county"])
    if source["layout"] == "detail-pages":
        return parse_detail_pages(pages, source["county"])
    if source["layout"] == "clarity-detail":
        return parse_clarity_detail(pages[0], source["county"], SCOPES[source["state"]])
    if source["layout"] == "precinct-sheets":
        return parse_precinct_sheets(pages)
    if source["layout"] in county_scan_reports.LAYOUTS:
        return county_scan_reports.parse(source["layout"], pages, source["county"])
    if source["layout"] == "column-blocks":
        return parse_column_blocks(pages, source["county"])
    if source["layout"] == "geography":
        return parse_geography(pages, source["county"])
    if source["layout"] == "matrix":
        return parse_matrix(pages, source["county"], {"MI": contest_scope}.get(source.get("state")))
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
        by_layout = {"results-report": contest_scope, "precinct-detail": detail_scope, "clarity-detail": SCOPES.get(source["state"])}
        by_layout.update(dict.fromkeys(county_scan_reports.LAYOUTS, contest_scope))
        if source["layout"] == "matrix" and source["state"] == "MI":
            by_layout["matrix"] = contest_scope
        scope = by_layout.get(source["layout"], pennsylvania_scope)(contest["title"])
        spelled = [{**c, "name": source.get("names", {}).get(c["name"], c["name"])} for c in contest["choices"]]      # "Michael W. Frerichs" is the app's Mike Frerichs
        if scope and source["layout"] in county_scan_reports.LAYOUTS:
            spelled = respaced(matcher.races, scope, spelled)
        race, columns = candidate_columns(matcher, scope, "GENERAL", full_names(matcher.races, scope, spelled))
        if not race:
            details.append({"title": contest["title"], "status": "unmatched_race", "choices": [c["name"] for c in contest["choices"]]})
            continue
        if race.id in claimed:
            raise ValueError(f"Two contests of the report match race {race.id}")
        claimed.add(race.id)
        ratio = agreement(county_vote(db, race.id, county), columns, contest["totals"])
        if ratio is None and scope[1] is None and scope[0] in (OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER):
            details.append({"title": contest["title"], "race_id": race.id, "status": "district_not_printed_and_no_county_result"})
            continue
        # A contest with precincts that could not be read (scans) is short of the county by those precincts; their municipalities
        # are left out below.
        short = bool(contest.get("withheld"))
        if ratio is not None and scope[0] == OfficeType.GOVERNOR:
            checks.append((ratio, short))
        if ratio is not None and not (0.5 if short else 0.9) <= ratio <= 1.15:
            details.append({"title": contest["title"], "race_id": race.id, "status": "disagrees_with_county_result", "ratio": round(ratio, 4)})
            continue
        added, detail = municipal_rows(race.id, columns, contest, geography, county, name, source["page_url"])
        rows.extend(added)
        details.append({"title": contest["title"], "race_id": race.id, "county_agreement": None if ratio is None else round(ratio, 4), **detail})
    # The statewide contest is the proof the file is whole and belongs here.
    if not checks:
        raise ValueError("The Governor vote could not be compared with a county result already held")
    if not all((0.9 if short else 0.97) <= r <= 1.08 for r, short in checks):
        raise ValueError(f"The report's Governor vote is {checks[0][0]:.3f} of the county result held; not stored")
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
