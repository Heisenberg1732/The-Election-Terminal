"""Client for Elections BC's own election-night reporting (ENR) pages, used for
British Columbia's 2026 provincial general election (October 24, 2026).

Source: Elections BC's ENR site, served from the Azure blob container
electionsbcenr.blob.core.windows.net/electionsbcenr/. For the 2024 general
election its "Results by Candidate" page was
Results_7097_GE-2024-10-19_Candidate.html -- one page, one table
(#tblReport) with a row per candidate grouped by electoral district, plus
per-district ballot-box progress lines and a header of province-wide figures
(percent of ballot boxes reporting, turnout, total valid votes) and the
"As of ..." time stamp. That structure was read from a real archived copy of
the 2024 page (see tests/fixtures/bc_enr_candidate_2024_sample.html, a
trimmed real extract) and is what this parser expects.

What could NOT be checked: the 2026 page. Elections BC has not published it
yet, and its file name carries an event number that is only assigned for the
event (7097 in 2024), so it cannot be guessed. discover_candidate_url()
therefore looks for the link on Elections BC's own results pages on election
night (or takes BC_ENR_CANDIDATE_URL from the environment). Until a page is
found and parses into candidate rows, nothing is written and the app keeps
saying that results are unavailable -- no number here is ever guessed.

Affiliation "IND" (and blank) is shown as "Independent", the same label the
2024 historical file uses.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

ENR_BASE = "https://electionsbcenr.blob.core.windows.net/electionsbcenr/"
ELECTION_DATE = "2026-10-24"
# Pages that link to the live results on election night.
DISCOVERY_PAGES = [
    "https://results.elections.bc.ca/",
    "https://elections.bc.ca/resources/results/provincial-election-results/",
    "https://elections.bc.ca/2026-provincial-election/",
]
_CANDIDATE_LINK_RE = re.compile(r"""([^\s"'<>=]*GE-2026-10-24_Candidate\.html)""")
USER_AGENT = "TheElectionTerminal/1.0 (election results map)"


@dataclass
class BcCandidate:
    name: str
    party: str
    votes: int
    vote_pct: float | None


@dataclass
class BcRiding:
    name: str
    candidates: list[BcCandidate] = field(default_factory=list)
    total_valid_votes: int | None = None
    advance_boxes: tuple[int, int] | None = None  # (reported, total)
    final_day_boxes: tuple[int, int] | None = None
    out_of_district: str | None = None


@dataclass
class BcPage:
    as_of: str | None
    pct_boxes_reporting: float | None
    turnout_pct: float | None
    total_valid_votes: int | None
    registered_voters: int | None
    initial_count: str | None  # e.g. "Complete"
    final_count: str | None  # "Complete", or the scheduled date
    ridings: list[BcRiding]


def _int(text: str) -> int | None:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


def _pct(text: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", text or "")
    return float(m.group(1)) if m else None


def normalize_party(raw: str) -> str:
    party = re.sub(r"\s+", " ", raw or "").strip()
    if not party or party.upper() in ("IND", "INDEPENDENT", "NON-PARTISAN ASSOCIATION"):
        return "Independent"
    return party


def _boxes(text: str) -> tuple[int, int] | None:
    m = re.search(r"(\d[\d,]*)\s+of\s+(\d[\d,]*)\s+reported", text)
    return (_int(m.group(1)), _int(m.group(2))) if m else None


def parse_candidate_page(html: str) -> BcPage:
    """Parse one ENR "Results by Candidate" page. Returns an empty ridings list
    (never a partial guess) if the results table is not there."""
    soup = BeautifulSoup(html, "lxml")

    stages: dict[str, str] = {}
    figures: dict[str, str] = {}
    for box in soup.select("div.box"):
        main = box.select_one(".main-line")
        small = box.select_one(".small-line")
        if not main:
            continue
        main_text = main.get_text(" ", strip=True)
        small_text = small.get_text(" ", strip=True) if small else ""
        if main_text.upper() in ("INITIAL COUNT", "FINAL COUNT"):
            stages[main_text.upper()] = small_text
        else:
            figures[small_text.lower()] = main_text

    def figure(fragment: str) -> str | None:
        for key, value in figures.items():
            if fragment in key:
                return value
        return None

    as_of_el = soup.select_one(".push-right")
    as_of = None
    if as_of_el:
        m = re.search(r"As of\s+(.+)", as_of_el.get_text(" ", strip=True))
        as_of = m.group(1).strip() if m else None

    table = soup.select_one("table#tblReport")
    ridings: dict[str, BcRiding] = {}
    order: list[str] = []
    if table is not None:
        for tr in table.select("tbody tr"):
            ed = (tr.get("data-ed") or "").strip()
            if not ed:
                continue
            riding = ridings.get(ed)
            if riding is None:
                riding = ridings[ed] = BcRiding(name=ed)
                order.append(ed)
            cells = tr.find_all("td", recursive=False)
            text = tr.get_text(" ", strip=True)
            if "ballot boxes" in text and "|" in text:
                if text.lower().startswith("advance"):
                    riding.advance_boxes = _boxes(text)
                elif "final voting day" in text.lower():
                    riding.final_day_boxes = _boxes(text)
                continue
            if "Out-of-district" in text:
                riding.out_of_district = text.split("|", 1)[-1].strip()
                continue
            # Two layouts exist. The 2024 page has six cells per candidate row (name in cell 2, party 3, votes 4, share 5). The 2026 election-night page has five
            # (district, name, party, votes, share), and its "Total Valid Votes" row is district/label/blank/votes/share. Both are read; anything else is skipped.
            if len(cells) == 6 and cells[2].get_text(strip=True):
                votes = _int(cells[4].get_text())
                if votes is None:
                    continue
                riding.candidates.append(BcCandidate(
                    name=re.sub(r"\s+", " ", cells[2].get_text(" ", strip=True)),
                    party=normalize_party(cells[3].get_text(" ", strip=True)),
                    votes=votes,
                    vote_pct=_pct(cells[5].get_text()),
                ))
            elif len(cells) == 5:
                label = cells[1].get_text(" ", strip=True)
                if label.lower() == "total valid votes":
                    riding.total_valid_votes = _int(cells[3].get_text())
                # An unaffiliated candidate's party cell is empty (Clint Lambert, Nechako Lakes, 2026): the name and vote count make the row a candidate, never the party.
                elif label and label.lower() not in ("rejected ballots*", "rejected ballots", "total considered votes"):
                    votes = _int(cells[3].get_text())
                    if votes is None:
                        continue
                    riding.candidates.append(BcCandidate(
                        name=re.sub(r"\s+", " ", cells[1].get("data-canname") or label),
                        party=normalize_party(cells[2].get_text(" ", strip=True)),
                        votes=votes,
                        vote_pct=_pct(cells[4].get_text()),
                    ))
            elif len(cells) >= 3 and cells[0].get("colspan") == "4":
                riding.total_valid_votes = _int(cells[1].get_text())

    return BcPage(
        as_of=as_of,
        pct_boxes_reporting=_pct(figure("ballot boxes reporting") or ""),
        turnout_pct=_pct(figure("turnout") or ""),
        total_valid_votes=_int(figure("total valid votes") or ""),
        registered_voters=_int(figure("registered voters") or ""),
        initial_count=stages.get("INITIAL COUNT"),
        final_count=stages.get("FINAL COUNT"),
        ridings=[ridings[k] for k in order if ridings[k].candidates],
    )


def discover_candidate_url(session: requests.Session | None = None) -> str | None:
    """The 2026 "Results by Candidate" page's URL: BC_ENR_CANDIDATE_URL if set,
    else the first link to it on Elections BC's results pages."""
    override = os.environ.get("BC_ENR_CANDIDATE_URL")
    if override:
        return override
    http = session or requests.Session()
    for page in DISCOVERY_PAGES:
        try:
            resp = http.get(page, headers={"User-Agent": USER_AGENT}, timeout=30)
            resp.raise_for_status()
        except requests.RequestException:
            continue
        m = _CANDIDATE_LINK_RE.search(resp.text)
        if m:
            token = m.group(1)
            # a bare file name lives in the ENR blob container
            return urljoin(page, token) if "/" in token else urljoin(ENR_BASE, token)
    return None


def fetch_page(url: str, session: requests.Session | None = None) -> BcPage:
    http = session or requests.Session()
    resp = http.get(url, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    return parse_candidate_page(resp.text)
