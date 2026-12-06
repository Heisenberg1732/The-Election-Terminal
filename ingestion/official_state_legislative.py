"""District results for 2026 state legislative general elections, read from each state's OWN election-results site.

The Wikipedia articles (load_state_legislative_races.py) and the election-night feeds leave holes: seven states have no district boxes at all, and several feeds stopped at an
election-night count. A state's election authority publishes every contest; each fetcher below turns one such site into `Contest` rows and the shared writer puts them in the
database exactly as the other loaders do (a statewide ResultSnapshot row per candidate, county_fips NULL). Nothing is estimated: a number is a number the state published.

What is written, per contest the state lists that matches a district in the database:
  - candidates the database lacks are added (name and party as the state prints them); the state's vote total for every candidate, write-in lines included;
  - pct_reporting 1.0 only when the state says its count is complete (`Contest.complete`); then, if the leader's margin is not within recount range, the winner(s) -- one per seat --
    are flagged and the race is CALLED (CallBasis.MATH_CLINCHED: a complete count, not a certification the state has declared);
  - a race the database already holds as CALLED is never touched (a conflicting winner is only reported).

Usage:  python -m ingestion.official_state_legislative KY [--apply]        (dry run unless --apply)
Loads change the database: **run them again on the server after a publish.**
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from app.db import SessionLocal
from app.models.election import CallBasis, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State
from app.services.us_general_results import name_key
from app.services.wikipedia_legislative import norm_district_id

GENERAL_DATE = date(2026, 11, 3)
GEO_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "legislative"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
REPORTING_BASIS = "official_state_results"
NOT_A_PERSON = {"writein", "writeins", "scattering", "scattered", "other", "totalwriteins"}
MIN_CALL_SHARE = 0.002           # a margin under 0.2% of the vote per seat is recount territory: the count is stored, the race is left uncalled


@dataclass
class Cand:
    name: str
    party: str | None
    votes: int


@dataclass
class Contest:
    chamber: str                  # "upper" | "lower"
    district: str
    candidates: list[Cand] = field(default_factory=list)
    complete: bool = True         # the state says every precinct / county is in
    seats: int | None = None      # known multi-member seat count, else the database's
    declared: list[str] | None = None   # the winners the state itself names (a certified result); else they are the leaders of a complete count


def _to_int(text: str) -> int:
    return int(re.sub(r"[^\d]", "", text) or 0)


_NAME_NOISE = re.compile(r"\b(state\s+house|state\s+senate|house|senate|senatorial|legislative|representative|assembly|council)?\s*(district|dist)\b|\bstate (house|senate)\b", re.I)
_GEO_CACHE: dict[tuple[str, str], dict[str, str]] = {}


def _name_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _NAME_NOISE.sub(" ", text.lower().replace("–", "-")))


def district_code(fips: str, chamber: str, name: str) -> str | None:
    """The database's district id for a name a state prints ("Addison 1 State House District"), from the Census district file the map draws."""
    key = (fips, chamber)
    if key not in _GEO_CACHE:
        path = GEO_DIR / f"{fips}_{chamber}.geojson"
        table: dict[str, str] = {}
        if path.exists():
            for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
                table[_name_key(f["properties"].get("name") or "")] = f["properties"]["id"]
        _GEO_CACHE[key] = table
    return _GEO_CACHE[key].get(_name_key(name))


# ---------------------------------------------------------------- Kentucky

KY_URL = "https://vrsws.sos.ky.gov/liveresults/Statewide"
KY_PARTY = {"1": "DEM", "2": "REP", "6": "IND"}
KY_ORDINAL = re.compile(r"(\d+)(?:st|nd|rd|th)\s+(?:Representative|Senatorial) District", re.I)


def parse_ky(html: str) -> list[Contest]:
    """The Kentucky State Board of Elections' election-night site: one page lists every contest with every candidate's votes. "Counties Reporting: 120 / 120" marks a complete count."""
    m = re.search(r"Counties Reporting:\s*(\d+)\s*/\s*(\d+)", html)
    complete = bool(m and m.group(1) == m.group(2))
    out: list[Contest] = []
    for block in re.split(r'(?=<div class="divTable">)', html):
        head = re.search(r'<div class="divTableHeadCell" style="width:60%">(.*?)<span', block, re.S)
        if not head:
            continue
        title = re.sub(r"\s+", " ", head.group(1)).strip()
        kind = re.match(r"STATE (REPRESENTATIVE|SENATOR)\b", title)
        d = KY_ORDINAL.search(title)
        if not kind or not d:
            continue
        contest = Contest("lower" if kind.group(1) == "REPRESENTATIVE" else "upper", d.group(1), complete=complete)
        for row in re.finditer(r'<div class="divTableRow resultTableRow[^"]*"[^>]*?partyid="(\d*)"[^>]*>\s*<div class="divTableCell candidateCell">\s*(.*?)\s*</div>.*?<div class="divTableCell dataCell">\s*([\d,]+)\s*-', block, re.S):
            party_id, name, votes = row.groups()
            contest.candidates.append(Cand(_ky_name(re.sub(r"\s+", " ", name).strip()), KY_PARTY.get(party_id), _to_int(votes)))
        if contest.candidates:
            out.append(contest)
    return out


def _ky_name(name: str) -> str:
    """"Steven Jack RUDY" -> "Steven Jack Rudy" (the state upper-cases the surname)."""
    return " ".join(w.capitalize() if w.isupper() and len(w) > 1 and not re.fullmatch(r"[IVX]+|JR\.?|SR\.?", w) else w for w in name.split())


def fetch_ky() -> list[Contest]:
    r = httpx.get(KY_URL, headers=HEADERS, timeout=120, follow_redirects=True)
    r.raise_for_status()
    return parse_ky(r.text)


# ---------------------------------------------------------------- Vermont

VT_URL = "https://electionarchive.vermont.gov/api/graphql_pr"
VT_QUERY = """query($f: SearchFilters!, $p: Pagination!){ search(filters:$f, pagination:$p){ results {
  candidates{displayName nVotes isWinner} eventTypeDisplayName office{name} division{displayName} } } }"""
VT_FILTER = {"global": {"years": {"from": 2026, "to": 2026}}, "ballotQuestions": {"text": "", "types": [], "number": "", "divisions": []},
             "contests": {"candidates": [], "divisions": [], "offices": []}, "specialElectionsOnly": False, "voterStats": False, "stages": []}
VT_SUMMARY_LINES = {"total votes cast", "undervotes", "overvotes", "total ballots cast", "blank ballots"}


def parse_vt(results: list[dict]) -> list[Contest]:
    """The Vermont Elections Database (ElectionStats): every 2026 general-election House and Senate contest with the Secretary of State's certified totals and winner flags."""
    out: list[Contest] = []
    for row in results:
        office = (row.get("office") or {}).get("name")
        if row.get("eventTypeDisplayName") != "General Election" or office not in ("State Representative", "State Senate"):
            continue
        chamber = "lower" if office == "State Representative" else "upper"
        district = district_code("50", chamber, (row.get("division") or {}).get("displayName") or "")
        cands = [c for c in row["candidates"] if (c["displayName"] or "").strip().lower() not in VT_SUMMARY_LINES]
        if district is None or not cands:
            continue
        out.append(Contest(chamber, district, [Cand(c["displayName"], None, int(c["nVotes"] or 0)) for c in cands],
                           complete=True, declared=[c["displayName"] for c in cands if c.get("isWinner")]))
    return out


def fetch_vt() -> list[Contest]:
    results: list[dict] = []
    for page in range(1, 40):
        r = httpx.post(VT_URL, json={"query": VT_QUERY, "variables": {"f": VT_FILTER, "p": {"page": page, "size": 96}}},
                       headers={**HEADERS, "X-Elstats-Tenant": "vt2"}, timeout=120)
        r.raise_for_status()
        batch = r.json()["data"]["search"]["results"]
        if not batch:
            break
        results += batch
    return parse_vt(results)


# ---------------------------------------------------------------- Oregon

OR_BASE = "https://results.oregonvotes.gov/resultsSW.aspx?map=CTY&type="
OR_TITLE = re.compile(r"State (Representative|Senator), (\d+)(?:st|nd|rd|th) District")
OR_PRECINCTS = re.compile(r"(\d+)\s+out of\s+(\d+)\s+Precincts Reported", re.I)
OR_ROW = re.compile(r'display-results-box-d">\s*<h1>(.*?)</h1>\s*<h2 class="[^"]*">(.*?)</h2>.*?display-results-box-f">\s*<div>([\d,]*)</div>', re.S)


def parse_or(html: str) -> list[Contest]:
    """The Oregon Secretary of State's results site: one page per chamber lists each district's candidates and "N out of N Precincts Reported"."""
    out: list[Contest] = []
    for block in html.split('class="display-results-box-wrapper"')[1:]:
        title = OR_TITLE.search(block)
        if not title:
            continue
        prec = OR_PRECINCTS.search(block)
        contest = Contest("lower" if title.group(1) == "Representative" else "upper", title.group(2), complete=bool(prec and prec.group(1) == prec.group(2)))
        for name, party, votes in OR_ROW.findall(block):
            contest.candidates.append(Cand(re.sub(r"\s+", " ", name).strip(), (party.strip() or None), _to_int(votes)))
        if contest.candidates:
            out.append(contest)
    return out


def _hidden_fields(html: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in re.finditer(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', html)}


def fetch_or() -> list[Contest]:
    """House districts 31-60 are on the page's second tab (an ASP.NET postback)."""
    out: list[Contest] = []
    with httpx.Client(headers=HEADERS, timeout=120, follow_redirects=True) as client:
        out += parse_or(client.get(OR_BASE + "SENATE").text)
        first = client.get(OR_BASE + "HOUSE")
        out += parse_or(first.text)
        form = _hidden_fields(first.text)
        form["ctl00$MainContent$btnHouse4"] = "31 - 60"
        out += parse_or(client.post(OR_BASE + "HOUSE", data=form).text)
    seen, unique = set(), []
    for c in out:
        if (c.chamber, c.district) not in seen:
            seen.add((c.chamber, c.district))
            unique.append(c)
    return unique


# ---------------------------------------------------------------- Maine

ME_DATA_PAGE = "https://www1.maine.gov/sos/cec/elec/data"
ME_PARTY = {"democratic": "DEM", "republican": "REP", "unenrolled": "IND", "green independent": "Green Independent", "libertarian": "LIB"}


def _person_name(text: str) -> str:
    """"Levesque, Jennifer L." -> "Jennifer L. Levesque"."""
    text = re.sub(r"\s+", " ", str(text)).strip()
    if "," in text:
        last, first = text.split(",", 1)
        first = first.strip()
        suffix = re.search(r"\s+(Jr\.?|Sr\.?|II|III|IV|V)$", first, re.I)
        if suffix:
            return f"{first[:suffix.start()]} {last.strip()} {suffix.group(1)}".strip()
        return f"{first} {last.strip()}".strip()
    return text


def parse_me(rows: list[tuple], chamber: str) -> list[Contest]:
    """The Maine Secretary of State's FINAL workbook for one chamber: a block per district (header, hometown row, party row, municipality rows, a Total row), single-member seats."""
    out: list[Contest] = []
    i = 0
    while i < len(rows):
        row = rows[i]
        if row and str(row[0] or "").strip().upper() == "DIST":
            names = [(c, _person_name(v)) for c, v in enumerate(row) if c >= 3 and v and str(v).strip().upper() not in ("BLANK", "TBC")]
            parties = rows[i + 2] if i + 2 < len(rows) else ()
            district = None
            j = i + 3
            while j < len(rows) and not (rows[j][2] and str(rows[j][2]).strip().lower() == "total" and rows[j][0] is None):
                if rows[j][0] is not None and district is None:
                    district = str(rows[j][0]).strip()
                j += 1
            if district and j < len(rows):
                total = rows[j]
                out.append(Contest(chamber, district, [Cand(name, ME_PARTY.get(str(parties[c] or "").strip().lower(), (str(parties[c]).strip() or None) if parties[c] else None), int(total[c] or 0))
                                                        for c, name in names], complete=True))
            i = j
        i += 1
    return out


def fetch_me() -> list[Contest]:
    import io
    import openpyxl
    headers = {"User-Agent": "Mozilla/5.0 (compatible; election-map-builder/1.0)"}      # maine.gov refuses a bare client name
    out: list[Contest] = []
    for label, chamber in (("State Senate", "upper"), ("Representative to the Legislature", "lower")):
        url = f"https://www.maine.gov/sos/sites/maine.gov.sos/files/inline-files/{label.replace(' ', '%20')}%20-%20FINAL.xlsx"
        r = httpx.get(url, headers=headers, timeout=120, follow_redirects=True)
        r.raise_for_status()
        ws = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True).worksheets[0]
        out += parse_me(list(ws.iter_rows(values_only=True)), chamber)
    return out


# ---------------------------------------------------------------- North Dakota

ND_API = "https://api.resultsnd.sos.nd.gov"
ND_TITLE = re.compile(r"State (Senator|Representative)(?: Unexpired \d-Year Term)? District (\w+)", re.I)


def parse_nd(contest_list: dict, results: dict) -> list[Contest]:
    """The North Dakota Secretary of State's results site: the contest list names every choice, the results call gives each contest's votes and the state's own winner flags."""
    names = contest_list["response"]["contests"]
    official = bool(results.get("isOfficial"))
    out: list[Contest] = []
    for cid, row in (results["response"]["contests"]).items():
        meta = names.get(cid) or names.get(str(row.get("contestID")))
        title = ND_TITLE.search((meta or {}).get("contestName") or "")
        if not meta or not title:
            continue
        cands, declared = [], []
        for ch in row["choices"]:
            info = meta["choices"].get(str(ch["choiceID"]), {})
            name = re.sub(r"\s+", " ", info.get("name") or "").strip()
            cands.append(Cand(name, info.get("partyID") or ch.get("partyID"), int(ch["totalVotes"] or 0)))
            if ch.get("isWinner"):
                declared.append(name)
        full = row["precinctsReporting"] >= row["totalPrecincts"] > 0
        out.append(Contest("upper" if title.group(1).lower() == "senator" else "lower", title.group(2), cands, complete=full,
                           seats=int(meta.get("voteFor") or 1), declared=declared if official else None))
    return out


def fetch_nd() -> list[Contest]:
    headers = {"User-Agent": "Mozilla/5.0 (compatible; election-map-builder/1.0)"}
    elections = httpx.get(f"{ND_API}/Election/GetElectionList", params={"cid": "north-dakota"}, headers=headers, timeout=60).json()
    general = next(e["electionID"] for e in elections if e["electionName"] == "2026 General Election")
    listing = httpx.get(f"{ND_API}/Contest/GetContestSearchList", params={"cid": "north-dakota", "electionID": general}, headers=headers, timeout=120).json()
    results = httpx.get(f"{ND_API}/Contest/GetContestResults", params={"cId": "north-dakota", "electionID": general, "contestType": "LEG"}, headers=headers, timeout=120).json()
    return parse_nd(listing, results)


# ---------------------------------------------------------------- Alabama

AL_URL = "https://www2.alabamavotes.gov/electionNight/statewideResultsByContest.aspx?ecode=1001305"
AL_HEADER = re.compile(r"STATE (SENATOR|REPRESENTATIVE), DISTRICT (\d+)$")
AL_PERCENT = re.compile(r"[\d.]+%$")
AL_NAME = re.compile(r"^(.*?)(?: \(([A-Z]+)\))?$")


def _page_lines(html_text: str) -> list[str]:
    import html as _html
    text = _html.unescape(re.sub(r"<[^>]+>", "\n", html_text)).replace("\xa0", " ")
    return [re.sub(r"\s+", " ", line).strip() for line in text.split("\n") if line.strip()]


def parse_al(pages: list[str]) -> list[Contest]:
    """The Alabama Secretary of State's "Unofficial Election Night Results" (the Probate Judges' county returns, every county reporting): a list of contests, each candidate then a percentage then votes."""
    out: list[Contest] = []
    current: Contest | None = None
    for page in pages:
        lines = _page_lines(page)
        counties = re.search(r"Counties Reported:\s*(\d+)\s*of\s*(\d+)", " ".join(lines))
        complete = bool(counties and counties.group(1) == counties.group(2))
        i = 0
        while i < len(lines):
            line = lines[i]
            header = AL_HEADER.match(line)
            if header:
                current = Contest("upper" if header.group(1) == "SENATOR" else "lower", header.group(2), complete=complete)
                out.append(current)
            elif line.isupper() and not AL_PERCENT.match(line):
                current = None
            elif current is not None and i + 2 < len(lines) and AL_PERCENT.match(lines[i + 1]) and re.fullmatch(r"[\d,]+", lines[i + 2]):
                m = AL_NAME.match(line)
                current.candidates.append(Cand(m.group(1).strip(), m.group(2), _to_int(lines[i + 2])))
                i += 2
            i += 1
    return [c for c in out if c.candidates]


def fetch_al() -> list[Contest]:
    import html as _html

    def hidden(h: str) -> dict[str, str]:
        return {m.group(1): _html.unescape(m.group(2)) for m in re.finditer(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', h)}

    with httpx.Client(headers={"User-Agent": "Mozilla/5.0 (compatible; election-map-builder/1.0)"}, timeout=120, follow_redirects=True) as client:
        pages = [client.get(AL_URL).text]
        total = int(re.search(r"Page: 1 of (\d+)", pages[0]).group(1))
        for _ in range(total - 1):
            form = hidden(pages[-1])
            form["__EVENTTARGET"], form["__EVENTARGUMENT"] = "cmdNext", ""
            pages.append(client.post(AL_URL, data=form).text)
    return parse_al(pages)


# ---------------------------------------------------------------- Tennessee

TN_URL = "https://sos-prod.tnsosgovfiles.com/s3fs-public/document/20261103ResultsbyOffice.pdf"
TN_HEADER = re.compile(r"^Tennessee (Senate|House of Representatives) District (\d+)$")
TN_ROW = re.compile(r"^\d+\s*(.+?) - ([A-Za-z .]+?) ([\d,]+)$")
TN_PARTY = {"republican": "REP", "democratic": "DEM", "independent": "IND"}


def parse_tn(text: str) -> list[Contest]:
    """The Tennessee Secretary of State's statewide "Results by Office" PDF for 3 Nov 2026: a block per district, one "rank Name - Party votes" line per candidate."""
    out: list[Contest] = []
    current: Contest | None = None
    for line in (l.strip() for l in text.splitlines()):
        header = TN_HEADER.match(line)
        if header:
            current = Contest("upper" if header.group(1) == "Senate" else "lower", header.group(2), complete=True)
            out.append(current)
        elif current is not None and (row := TN_ROW.match(line)):
            name, party, votes = row.groups()
            if name.strip().lower() in ("write-in", "write in"):          # "Write-In - John Bradley 2,053": the person comes second
                name, party = party, "Write-In"
            current.candidates.append(Cand(name.strip(), TN_PARTY.get(party.strip().lower(), party.strip()), _to_int(votes)))
        elif line.startswith("Tennessee ") or line.startswith("United States") or line.startswith("State of"):
            current = None if not line.startswith("State of") else current
    return [c for c in out if c.candidates]


def fetch_tn() -> list[Contest]:
    import io
    import pdfplumber
    r = httpx.get(TN_URL, headers={"User-Agent": "Mozilla/5.0 (compatible; election-map-builder/1.0)"}, timeout=180, follow_redirects=True)
    r.raise_for_status()
    with pdfplumber.open(io.BytesIO(r.content)) as pdf:
        return parse_tn("\n".join(page.extract_text() or "" for page in pdf.pages))


# ---------------------------------------------------------------- South Carolina

SC_BASE = "https://www.enr-scvotes.org/SC/127300"       # the 3 Nov 2026 general election on the State Election Commission's reporting site
SC_TITLE = re.compile(r"^State\s+(Senate|House of Representatives),?\s+District\s+(\d+)", re.I)
SC_PARTIES = {"REP": "REP", "DEM": "DEM", "UNC": "Unaffiliated", "GRN": "Green", "LIB": "LIB", "IND": "IND", "ALL": "Alliance", "CON": "Constitution", "AMR": "American", "WFP": "Working Families"}


def parse_sc(contests: list[dict]) -> list[Contest]:
    """The South Carolina State Election Commission's reporting site (the Clarity "summary.json" format): CH names carry a party prefix, W flags the winner(s) the state itself has declared.
    The site keeps no precinct counters, so a contest counts as complete only once the state has named a winner."""
    out: list[Contest] = []
    for row in contests:
        title = SC_TITLE.match(re.sub(r"\s+", " ", row.get("C") or "").strip())
        if not title:
            continue
        cands, declared = [], []
        for i, raw in enumerate(row["CH"]):
            raw = re.sub(r"\s+", " ", raw).strip()
            m = re.match(r"^([A-Z]{2,4}) (.+)$", raw)
            party, name = (SC_PARTIES.get(m.group(1), m.group(1)), m.group(2)) if m else (None, raw)
            cands.append(Cand(name, party, int(row["V"][i] or 0)))
            if (row.get("W") or [])[i:i + 1] == [1]:
                declared.append(name)
        out.append(Contest("upper" if title.group(1).lower() == "senate" else "lower", title.group(2), cands, complete=bool(declared), declared=declared or None))
    return out


def fetch_sc() -> list[Contest]:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"}        # the Clarity CDN refuses a bare client name
    version = httpx.get(f"{SC_BASE}/current_ver.txt", headers=headers, timeout=60).text.strip()
    r = httpx.get(f"{SC_BASE}/{version}/json/en/summary.json", headers=headers, timeout=120)
    r.raise_for_status()
    return parse_sc(r.json())


# ---------------------------------------------------------------- Enhanced Voting states (Utah)

EV_TITLE = re.compile(r"^State (Senate|House) District (\w+)", re.I)
EV_PARTY = {"republican": "REP", "democratic": "DEM"}


def _en(value) -> str:
    return next((t.get("text") for t in value or [] if t.get("languageId") == "en"), "") or ""


def parse_enhanced_voting(data: dict) -> list[Contest]:
    """An Enhanced Voting results site's "/elections/{state}/{id}/data" blob: every contest with its candidates' votes and "reportingUnits of totalUnits"."""
    out: list[Contest] = []
    for item in data["ballotItems"]:
        title = EV_TITLE.match(_en(item.get("name")).strip())
        if not title:
            continue
        status = item.get("reportingStatus") or {}
        cands, declared = [], []
        for opt in (item.get("summaryResults") or {}).get("ballotOptions") or []:
            name = _en(opt.get("name")).strip()
            name = "Write-in" if opt.get("isWriteIn") and not name else name.title() if name.isupper() else name
            party = _en((opt.get("party") or {}).get("name")).strip()
            cands.append(Cand(name, EV_PARTY.get(party.lower(), party or None), int(opt.get("voteCount") or 0)))
            if opt.get("isWinner"):
                declared.append(name)
        total = status.get("totalUnits") or 0
        out.append(Contest("upper" if title.group(1).lower() == "senate" else "lower", title.group(2), cands,
                           complete=bool(total and status.get("reportingUnits") == total), declared=declared or None))
    return out


def fetch_ut() -> list[Contest]:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"}
    base = "https://electionresults.utah.gov/results/public/api"
    elections = httpx.get(f"{base}/jurisdictions/utah", headers=headers, timeout=60).json()["elections"]
    general = next(e["publicElectionId"] for e in elections if e.get("electionDate") == "2026-11-03")
    r = httpx.get(f"{base}/elections/utah/{general}/data", headers=headers, timeout=180)
    r.raise_for_status()
    return parse_enhanced_voting(r.json())


FETCHERS = {"KY": fetch_ky, "VT": fetch_vt, "OR": fetch_or, "ME": fetch_me, "ND": fetch_nd, "AL": fetch_al, "TN": fetch_tn, "SC": fetch_sc, "UT": fetch_ut}


# ---------------------------------------------------------------- the shared writer

def _real(cands: list[Cand]) -> list[Cand]:
    return [c for c in cands if name_key(c.name) not in NOT_A_PERSON]


def decide(contest: Contest, seats: int) -> list[Cand] | None:
    """The winners of a complete count, or None when the count is incomplete, has too few candidates or is within recount range."""
    if not contest.complete:
        return None
    if contest.declared:
        keys = {name_key(n) for n in contest.declared}
        named = [c for c in contest.candidates if name_key(c.name) in keys]
        if named:
            return named
    ranked = sorted(_real(contest.candidates), key=lambda c: -c.votes)
    total = sum(c.votes for c in contest.candidates)
    if not ranked or total <= 0:
        return None
    if len(ranked) <= seats:
        return ranked if ranked[-1].votes > 0 or len(ranked) == 1 else None      # everyone on the ballot fills a seat
    gap = ranked[seats - 1].votes - ranked[seats].votes
    if gap <= 0 or gap / (total / seats) < MIN_CALL_SHARE:
        return None
    return ranked[:seats]


def _match(db_cands: list[Candidate], cand: Cand) -> Candidate | None:
    key = name_key(cand.name)
    by_key = {name_key(c.name): c for c in db_cands}
    if key in NOT_A_PERSON:                         # "Write-Ins" is the database's "Write-in" row whichever way the state spells it
        found = next((c for c in db_cands if name_key(c.name) in NOT_A_PERSON), None)
        if found is not None:
            return found
    if key in by_key:
        return by_key[key]
    parts = cand.name.replace(".", "").split()
    last = name_key(parts[-1]) if parts else ""
    first = name_key(parts[0])[:1] if parts else ""
    hits = [c for c in db_cands if name_key(re.sub(r"\([^)]*\)", "", c.name).split()[-1:][0] if c.name.split() else "") == last
            and name_key(c.name.split()[0])[:1] == first]
    return hits[0] if len(hits) == 1 else None


def apply_contests(db, abbr: str, contests: list[Contest], provider: str, dry_run: bool = True) -> dict:
    state = db.query(State).filter(State.abbr == abbr).one()
    offices = {}
    for o in db.query(Office).filter(Office.state_fips == state.fips, Office.type.in_([OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER])).all():
        offices[("upper" if o.type == OfficeType.STATE_LEG_UPPER else "lower", norm_district_id(o.district or ""))] = o
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    stats = {"contests": len(contests), "no_district": [], "no_race": [], "already_called": 0, "conflict": [], "written": 0, "called": 0, "left_open": []}
    for contest in contests:
        office = offices.get((contest.chamber, norm_district_id(contest.district)))
        if office is None:
            stats["no_district"].append(f"{contest.chamber} {contest.district}")
            continue
        race = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL, Race.election_date == GENERAL_DATE).first()
        if race is None:
            stats["no_race"].append(f"{contest.chamber} {contest.district}")
            continue
        seats = contest.seats or office.seats or 1
        winners = decide(contest, seats)
        if race.status == RaceStatus.CALLED:
            stats["already_called"] += 1
            latest: dict[int, ResultSnapshot] = {}
            for snap in db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None)).order_by(ResultSnapshot.timestamp.desc(), ResultSnapshot.id.desc()):
                latest.setdefault(snap.candidate_id, snap)
            held = {cid for cid, snap in latest.items() if snap.winner}
            theirs = {getattr(_match(list(race.candidates), w), "id", None) for w in winners or []}
            if winners and held and theirs != held:
                stats["conflict"].append(f"{contest.chamber} {contest.district}: state {[w.name for w in winners]} vs held {sorted(held)}")
            continue
        if dry_run:
            stats["written"] += 1
            stats["called"] += bool(winners)
            if not winners:
                stats["left_open"].append(f"{contest.chamber} {contest.district}")
            continue
        db_cands = list(race.candidates)
        rows = []
        for cand in contest.candidates:
            found = _match(db_cands, cand)
            if found is None:
                found = Candidate(race_id=race.id, name=cand.name, party=cand.party or "OTHER", incumbent=False, withdrawn=False)
                db.add(found)
                db.flush()
                db_cands.append(found)
            rows.append((found, cand))
        db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None)).delete(synchronize_session=False)
        won = {name_key(w.name) for w in winners or []}
        total = sum(c.votes for c in contest.candidates)
        for found, cand in rows:
            db.add(ResultSnapshot(
                race_id=race.id, county_fips=None, candidate_id=found.id, votes=cand.votes, vote_pct=(cand.votes / total if total else None),
                pct_reporting=1.0 if contest.complete else 0.5, timestamp=now, is_final=False,
                winner=(True if name_key(cand.name) in won else None), reporting_basis=REPORTING_BASIS if contest.complete else "source_progress", source_provider=provider,
            ))
        stats["written"] += 1
        if winners:
            race.status, race.call_basis, race.called_at = RaceStatus.CALLED, CallBasis.MATH_CLINCHED, now
            stats["called"] += 1
        else:
            race.status = RaceStatus.LIVE
            stats["left_open"].append(f"{contest.chamber} {contest.district}")
    if not dry_run:
        db.commit()
    return stats


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("state", choices=sorted(FETCHERS))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--save", metavar="FILE", help="write the fetched contests to a JSON file (for a source that refuses the server)")
    ap.add_argument("--load", metavar="FILE", help="read contests from a --save file instead of fetching")
    args = ap.parse_args(argv)
    if args.load:
        contests = [Contest(c["chamber"], c["district"], [Cand(**x) for x in c["candidates"]], c["complete"], c["seats"], c["declared"])
                    for c in json.loads(Path(args.load).read_text(encoding="utf-8"))]
    else:
        contests = FETCHERS[args.state]()
    if args.save:
        Path(args.save).write_text(json.dumps([asdict(c) for c in contests]), encoding="utf-8")
    with SessionLocal() as db:
        stats = apply_contests(db, args.state, contests, f"official:{args.state}", dry_run=not args.apply)
    for key, value in stats.items():
        print(f"{key}: {value if not isinstance(value, list) else (len(value), value[:12])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
