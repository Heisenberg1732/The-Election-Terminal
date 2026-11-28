"""Alaska's ranked-choice tabulation, read from the Division of Elections' own "RCV Detailed Report".

After the general election the Division publishes one report per ranked-choice contest as a tab-delimited text file (UTF-16, written by its reporting software), next to the PDF of the same name:

    https://www.elections.alaska.gov/results/<YY>GENR/US REP.txt     (U.S. House)
    https://www.elections.alaska.gov/results/<YY>GENR/US SEN.txt     (U.S. Senate)

The layout was confirmed against the real 2022 report (tests/fixtures/alaska_rcv_detailed_2022_us_rep.txt). The Division files the 2026 report only after it runs the tabulation (a week or so after
the election), so until then the URL answers 404 and nothing is shown: the standings come only from this report, never from a model of how second choices might fall.

Per round the report lists every candidate's continuing votes, then Blanks / Exhausted / Overvotes / Remainder Points. Only candidates are kept here; the other lines are ballots that carry no
candidate. Pure functions plus one fetch helper; the database side lives in ingestion/load_ak_rcv.py.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from app.services import alaska_client

REPORT_BASE_URL = "https://www.elections.alaska.gov/results/26GENR"
# The report's file stem per contest (confirmed for the House and Senate in the 2022 results directory).
REPORT_STEMS = {"HOUSE": "US REP", "SENATE": "US SEN"}
_NON_CANDIDATE_LINES = {"blanks", "exhausted", "overvotes", "remainder points"}
_ROUND_RE = re.compile(r"^Round\s+(\d+)$")
_TIMESTAMP_RE = re.compile(r"(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2})")


@dataclass(frozen=True)
class RcvLine:
    name: str          # as the report prints it: "Begich, Nick"
    votes: int         # continuing votes this round


@dataclass
class RcvReport:
    contest: str | None = None           # "U.S. Representative"
    official: bool = False               # "Official results" vs "Unofficial results"
    generated_at: datetime | None = None
    rounds: dict[int, list[RcvLine]] = field(default_factory=dict)

    @property
    def final_round(self) -> int:
        return max(self.rounds)

    def winner(self) -> RcvLine | None:
        """The candidate holding more than half of the final round's continuing votes; None when the tabulation has not reached a majority yet."""
        if not self.rounds:
            return None
        lines = self.rounds[self.final_round]
        total = sum(line.votes for line in lines)
        top = max(lines, key=lambda line: line.votes)
        return top if total and top.votes * 2 > total else None


def report_url(office: str, base: str = REPORT_BASE_URL) -> str:
    return f"{base}/{REPORT_STEMS[office].replace(' ', '%20')}.txt"


def decode_report(raw: bytes) -> str:
    """The Division's report is UTF-16 with a byte-order mark; fall back to UTF-8 for a re-saved copy."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig", errors="replace")


def _votes(cell: str) -> int | None:
    cell = (cell or "").replace(",", "").strip()
    return int(cell) if cell.isdigit() else None


def parse_report(text: str) -> RcvReport:
    report = RcvReport()
    for row in csv.reader(io.StringIO(text), delimiter="\t"):
        cells = [c.strip() for c in row]
        if len(cells) < 5:
            continue
        if cells[1] in ("Official results", "Unofficial results"):
            report.contest = cells[0]
            report.official = cells[1].lower().startswith("official")
            stamp = next((m.group(1) for c in cells for m in [_TIMESTAMP_RE.search(c)] if m), None)
            if stamp:
                report.generated_at = datetime.strptime(stamp, "%m/%d/%Y %H:%M")
            continue
        match = _ROUND_RE.match(cells[1])
        # A standings row has the candidate in column 3 and their vote count in column 4; the later transfer-detail rows leave those blank.
        if not match or not cells[2] or cells[2].lower() in _NON_CANDIDATE_LINES:
            continue
        votes = _votes(cells[3])
        if votes is None:
            continue
        round_number = int(match.group(1))
        # The report keeps listing an eliminated candidate with 0 votes in every later round; "eliminated" here means absent from the next round, so those lines are dropped.
        if round_number > 1 and votes == 0:
            continue
        report.rounds.setdefault(round_number, []).append(RcvLine(cells[2], votes))
    return report


# ---- matching the report's names to this app's candidates -----------------------------------------------------------------------------------------------------------------------
def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip()


_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def name_parts(report_name: str) -> tuple[str, list[str]]:
    """("begich", ["nick"]) from "Begich, Nick"; ("mcdermott", ["james", "c", "jim"]) from 'McDermott, James C. "Jim"'."""
    last, _, rest = report_name.partition(",")
    last_tokens = [t for t in _fold(last).split() if t not in _SUFFIXES]
    return (last_tokens[-1] if last_tokens else _fold(last)), [t for t in _fold(rest).split() if t not in _SUFFIXES]


def match_candidate(report_name: str, candidates: list) -> object | None:
    """The one candidate (an object with .name) whose surname matches and whose given name shares a token with the report's; None when there is no unambiguous match."""
    last, given = name_parts(report_name)
    pool = []
    for candidate in candidates:
        tokens = [t for t in _fold(candidate.name).split() if t not in _SUFFIXES]
        if tokens and tokens[-1] == last or last in tokens:
            pool.append((candidate, tokens))
    if len(pool) == 1:
        return pool[0][0]
    shared = [c for c, tokens in pool if given and set(given) & set(tokens)]
    return shared[0] if len(shared) == 1 else None


async def fetch_report(office: str, base: str = REPORT_BASE_URL) -> RcvReport | None:
    """The published report, or None while the Division has not posted it (404) -- anything else raises."""
    async with httpx.AsyncClient(timeout=30.0, verify=alaska_client.ssl_context(), headers=alaska_client.HEADERS, follow_redirects=True) as client:
        response = await client.get(report_url(office, base))
    if response.status_code == 404:
        return None
    response.raise_for_status()
    report = parse_report(decode_report(response.content))
    return report if report.rounds else None
