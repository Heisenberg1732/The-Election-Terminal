"""Client for Elections Alberta's results pages for the October 19, 2026
referendum (ten questions, each on its own ballot).

Source: https://officialresults.elections.ab.ca/. That site's own page script
(read from a real copy of its 2021 referendum page) routes a 2026 referendum
event -- an EventId from 202601 to 202610, one per question -- to
orEDResultsReferendum2026.cfm?EventId=<id>, an electoral-division results
page. That script is the only evidence for the URL pattern: as of this build
(2026-10-14) those URLs answer with the site's generic landing page, because
no results exist yet, so this module has not seen a real 2026 results page.

The parser is therefore written to the layout of the closest real pages that
do exist -- the 2021 referendum results (a table with Yes and No columns, a
"Provincial Total" row, then one row per jurisdiction) and the by-election
electoral-division pages (a leading electoral-division column, a showTotal
row) -- and finds columns by their header text instead of by position. If the
2026 page lays things out differently, parse_question_page() returns None
rather than guess, and the app keeps showing "results not published yet".

Elections Alberta's own wording decides whether a page counts as official: a
page that says "unofficial" (or does not say "official") is reported as
unofficial.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://officialresults.elections.ab.ca/"
QUESTION_COUNT = 10
USER_AGENT = "TheElectionTerminal/1.0 (election results map)"


@dataclass
class Division:
    name: str
    number: str | None
    yes: int
    no: int
    polls_reporting: int | None = None     # voting areas/locations in this division that have reported (any question)
    total_polls: int | None = None


@dataclass
class QuestionResult:
    yes: int
    no: int
    divisions: list[Division] = field(default_factory=list)
    is_official: bool = False


def question_url(number: int) -> str:
    return f"{BASE_URL}orEDResultsReferendum2026.cfm?EventId=2026{number:02d}"


def _first_int(cell) -> int | None:
    for piece in cell.stripped_strings:
        digits = re.sub(r"[^\d]", "", piece.split("%")[0]) if "%" not in piece else ""
        if digits:
            return int(digits)
    return None


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def parse_question_page(html: str) -> QuestionResult | None:
    soup = BeautifulSoup(html, "lxml")
    page_text = soup.get_text(" ", strip=True).lower()
    for table in soup.find_all("table"):
        head = table.find("tr")
        if head is None:
            continue
        headers = [_clean(c.get_text(" ")).lower() for c in head.find_all(["th", "td"])]
        # Question 10 is a choice between two options, not Yes/No: Option 1 sits where Yes does and Option 2 where No does
        pair = next((p for p in (("yes", "no"), ("option 1", "option 2")) if p[0] in headers and p[1] in headers), None)
        if pair is None:
            continue
        yes_idx, no_idx = headers.index(pair[0]), headers.index(pair[1])
        total = None
        divisions: list[Division] = []
        for tr in table.find_all("tr")[1:]:
            cells = tr.find_all(["td", "th"])
            if len(cells) <= max(yes_idx, no_idx):
                # a totals row can use a colspan on its label; align from the right
                offset = len(headers) - len(cells)
                if offset <= 0 or len(cells) <= max(yes_idx, no_idx) - offset:
                    continue
                yes_cell, no_cell = cells[yes_idx - offset], cells[no_idx - offset]
                label_cells = cells[: max(0, yes_idx - offset)]
            else:
                # a division row can have one cell more than the header row (its heading spans the number and the name): align from the right
                extra = len(cells) - len(headers)
                yes_cell, no_cell = cells[yes_idx + extra], cells[no_idx + extra]
                label_cells = cells[: yes_idx + extra]
            yes, no = _first_int(yes_cell), _first_int(no_cell)
            if yes is None or no is None:
                continue
            # only the first line of a cell: an accordion cell carries a "results
            # also include ..." note after the jurisdiction's name
            label_texts = [_clean(next(c.stripped_strings, "")) for c in label_cells]
            label = next((t for t in reversed(label_texts) if t and not re.fullmatch(r"[\d,\s]+", t)), "")
            is_total = "showtotal" in (tr.get("class") or []) or re.search(r"\btotal\b", label, re.I) is not None
            if is_total:
                if total is None:
                    total = (yes, no)
                continue
            # the electoral-division number, from a column headed "ED" (not, say,
            # the count of electors who voted)
            number = next(
                (t for t, h in zip(label_texts, headers) if re.fullmatch(r"\d{1,3}", t) and re.match(r"ed\b", h)),
                None,
            )
            if label:
                divisions.append(Division(name=label, number=number, yes=yes, no=no))
        if total is None and divisions:
            total = (sum(d.yes for d in divisions), sum(d.no for d in divisions))
        if total is None:
            continue
        official = "official" in page_text and "unofficial" not in page_text
        return QuestionResult(yes=total[0], no=total[1], divisions=divisions, is_official=official)
    return None


def fetch_question(number: int, session: requests.Session | None = None) -> QuestionResult | None:
    http = session or requests.Session()
    resp = http.get(question_url(number), headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    return parse_question_page(resp.text)


# ---------------------------------------------------------------------------------------------------------------------------------------
# Elections Alberta's UNOFFICIAL results site, https://results.elections.ab.ca/ (verified live on 2026-10-20, the day after the vote). Its page
# (/8400) is a shell whose script polls a JSON endpoint, /data/8400?version=<page version>&questions=<id>&wards=<any ward>:
#   referendumResults.widgets.summary  {valid, pollsReporting, totalPolls}   -- voting areas/locations reporting, across all 10 questions
#   referendumResults.votes.questionStats[]  {questionID, yesVotes, noVotes, wardStats[]}
# wardStats (one entry per electoral division: ward "01".."87", yesVotes, noVotes, per-poll detail) is filled only for the question asked for.
# The page's own `questions` list maps questionID to question number (question 10 has questionID 11), and its `wards` list names the divisions
# ("01 - Calgary-Acadia"). Question 10 is a choice, not Yes/No: the feed's yesVotes is "Option 1 (Remain)" and noVotes is "Option 2
# (Referendum)", as the page's own column headings say. Everything here is unofficial and partial until the official results (October 29).
# ---------------------------------------------------------------------------------------------------------------------------------------
UNOFFICIAL_BASE = "https://results.elections.ab.ca"
UNOFFICIAL_EVENT = "8400"


@dataclass
class UnofficialSummary:
    valid_votes: int | None
    polls_reporting: int | None
    total_polls: int | None
    last_updated: str | None


def parse_unofficial_page(html: str) -> tuple[str, dict[int, int], dict[str, str]]:
    """(page version, {question number: questionID}, {ward '01': division name}) from the results page's own options block."""
    version = re.search(r"version:\s*'([^']+)'", html)
    questions = re.search(r"questions:\s*(\[.*?\]),\s*\n\s*wards:", html, re.S)
    wards = re.search(r"wards:\s*(\[.*?\]),\s*\n\s*wardCount", html, re.S)
    if not (version and questions and wards):
        raise ValueError("unrecognised Elections Alberta unofficial results page")
    import json
    q_ids = {int(q["questionNumber"]): int(q["questionID"]) for q in json.loads(questions.group(1))}
    names = {w["ward"]: re.sub(r"^\d+\s*-\s*", "", w["wardName"]).strip() for w in json.loads(wards.group(1))}
    return version.group(1), q_ids, names


def parse_unofficial_question(payload: dict, question_id: int, names: dict[str, str]) -> QuestionResult | None:
    """The question's result from one /data response; None if the feed carries no totals for it yet."""
    for stat in ((payload.get("referendumResults") or {}).get("votes") or {}).get("questionStats") or []:
        if int(stat.get("questionID", -1)) != question_id:
            continue
        if stat.get("yesVotes") is None or stat.get("noVotes") is None:
            return None
        # The feed's per-division voting-area counts (referendumResults.wards) are for the division as a whole: a voting area counts as
        # reporting once at least one question from it has come in (the site's own definition), so they are not per-question.
        polls = {w["ward"]: (w.get("pollsReporting"), w.get("totalPolls")) for w in (payload.get("referendumResults") or {}).get("wards") or []}
        divisions = []
        for w in stat.get("wardStats") or []:
            reporting, total = polls.get(w["ward"], (None, None))
            divisions.append(Division(name=names.get(w["ward"], w["ward"]), number=w["ward"], yes=int(w.get("yesVotes") or 0), no=int(w.get("noVotes") or 0),
                                      polls_reporting=reporting, total_polls=total))
        return QuestionResult(yes=int(stat["yesVotes"]), no=int(stat["noVotes"]), divisions=divisions, is_official=False)
    return None


def fetch_unofficial(session: requests.Session | None = None) -> tuple[dict[int, QuestionResult], UnofficialSummary] | None:
    """Every question's unofficial result (keyed by question number) plus the feed's own reporting summary; None if the site is unreachable
    or shows no votes yet."""
    http = session or requests.Session()
    headers = {"User-Agent": USER_AGENT}
    page = http.get(f"{UNOFFICIAL_BASE}/{UNOFFICIAL_EVENT}", headers=headers, timeout=60)
    page.raise_for_status()
    version, q_ids, names = parse_unofficial_page(page.text)
    first_ward = next(iter(names))
    results: dict[int, QuestionResult] = {}
    summary = UnofficialSummary(None, None, None, None)
    for number, qid in sorted(q_ids.items()):
        resp = http.get(f"{UNOFFICIAL_BASE}/data/{UNOFFICIAL_EVENT}", params={"version": version, "questions": qid, "wards": first_ward},
                        headers=headers, timeout=60)
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("forceFullRefresh"):
            raise ValueError("Elections Alberta's results page version changed; refusing to guess the new layout")
        widget = ((payload.get("referendumResults") or {}).get("widgets") or {}).get("summary") or {}
        summary = UnofficialSummary(widget.get("valid"), widget.get("pollsReporting"), widget.get("totalPolls"), payload.get("lastUpdated"))
        result = parse_unofficial_question(payload, qid, names)
        if result is not None and (result.yes or result.no):
            results[number] = result
    return (results, summary) if results else None
