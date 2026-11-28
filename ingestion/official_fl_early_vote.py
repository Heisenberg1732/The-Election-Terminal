"""Florida Division of Elections: the official daily county Vote-by-Mail and Early Voting reports for the 3 November 2026 general election (improvements.txt, stage C).

Discovery: https://countyfilesvbm-ev.floridados.gov/VoteByMailEarlyVotingReports/PublicStats names the election (number 49894, 11/03/2026) and links three tab-separated files on
https://electionfiles.floridados.gov/countyballotreportfiles/ -- Stats_<election>_VbmProvided.txt, _VbmVoted.txt and _EarlyVoted.txt. The state says counties report once daily by 8 a.m. with later
refreshes for delayed files. The adapter follows the page's links (never a guessed endpoint), verifies each file's own ElectionDate/ElectionName, and reads each file's `CompileDate` as its as-of.

Definitions (as the files label them):
  VbmVoted    "Voted Vote-by-Mail"                                    -> `returned`   (mail ballots returned)
  EarlyVoted  "Voted Early"                                           -> `inperson`   (in-person early votes)
  VbmProvided "Vote-by-Mail Provided (Not Yet Returned)"              -> `outstanding` (mail ballots sent and NOT yet returned -- outstanding, not "all requests ever issued")
Columns TotalRep / TotalDem / TotalOth / TotalNpa are the voter's registered party (Republican, Democratic, Other, No Party Affiliation); a "State Totals" row is the state's own total, checked
against the county rows. These are ballots by registered party, never votes for anyone. Florida's own county data is what civicAPI republishes, so the two are alternatives for the same ballots and
are never added.

Run: python -m ingestion.official_fl_early_vote
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

from ingestion import official_early_vote as common

OUT = common.STATIC / "early_vote_official_fl.json"
PAGE = "https://countyfilesvbm-ev.floridados.gov/VoteByMailEarlyVotingReports/PublicStats"
ELECTION_DATE = "11/03/2026"
SOURCE = {"name": "Florida Division of Elections -- Vote-by-Mail and Early Voting reports", "url": PAGE, "authority": "official"}
FILES = {"VbmVoted": "returned", "EarlyVoted": "inperson", "VbmProvided": "outstanding"}
PARTY_COLUMNS = {"TotalRep": "Republican", "TotalDem": "Democratic", "TotalOth": "Other", "TotalNpa": "No Party Affiliation"}
DEFINITIONS = {
    "returned": "Vote-by-mail ballots returned, by registered party.",
    "inperson": "In-person early votes cast, by registered party.",
    "outstanding": "Vote-by-mail ballots provided and not yet returned (outstanding), by registered party.",
}


def discover(page_html: str) -> dict[str, str]:
    """{file kind: URL} from the page's links for the 2026 general election; raises when the page names a different election or a file is missing."""
    if ELECTION_DATE not in page_html:
        raise common.OfficialSourceError(f"the Florida page does not name the {ELECTION_DATE} election")
    urls = {}
    for kind in FILES:
        match = re.search(rf'href="(https://electionfiles\.floridados\.gov/countyballotreportfiles/Stats_\d+_{kind}\.txt)"', page_html)
        if not match:
            raise common.OfficialSourceError(f"the Florida page no longer links the {kind} report")
        urls[kind] = match.group(1)
    return urls


def _number(text: str) -> int:
    try:
        return int((text or "0").replace(",", "").strip() or 0)
    except ValueError:
        raise common.OfficialSourceError(f"non-numeric Florida count: {text!r}") from None


def _compile_date(text: str) -> datetime:
    """'10/25/2026  8:06AM' (Florida time) -> an aware datetime."""
    for fmt in ("%m/%d/%Y %I:%M%p", "%m/%d/%Y %H:%M"):
        try:
            return datetime.strptime(re.sub(r"\s+", " ", text.strip()), fmt).replace(tzinfo=ZoneInfo("America/New_York"))
        except ValueError:
            continue
    raise common.OfficialSourceError(f"unreadable Florida CompileDate: {text!r}")


def parse(text: str) -> tuple[dict, dict[str, dict], datetime]:
    """(state-totals row {party: n}, {county: {party: n}}, compile datetime) from one report file; validates the election, the row arithmetic and that the counties add up to the state row."""
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    state: dict | None = None
    counties: dict[str, dict] = {}
    compiled: datetime | None = None
    for row in reader:
        if row.get("ElectionDate", "").strip() != ELECTION_DATE or "General" not in (row.get("ElectionName") or ""):
            raise common.OfficialSourceError(f"unexpected Florida election row: {row.get('ElectionName')!r} {row.get('ElectionDate')!r}")
        parties = {label: _number(row.get(column)) for column, label in PARTY_COLUMNS.items()}
        if sum(parties.values()) != _number(row.get("GrandTotal")):
            raise common.OfficialSourceError(f"Florida {row.get('CountyName')}: parties add to {sum(parties.values()):,}, not {_number(row.get('GrandTotal')):,}")
        when = _compile_date(row.get("CompileDate", ""))
        compiled = when if compiled is None or when > compiled else compiled
        if (row.get("CountyName") or "").strip() == "State Totals":
            state = parties
        else:
            counties[row["CountyName"].strip()] = parties
    if state is None or not counties or compiled is None:
        raise common.OfficialSourceError("a Florida report has no State Totals row or no counties")
    for label in PARTY_COLUMNS.values():
        if sum(c[label] for c in counties.values()) != state[label]:
            raise common.OfficialSourceError(f"Florida {label}: counties add to {sum(c[label] for c in counties.values()):,}, the state row says {state[label]:,}")
    return state, counties, compiled


def build(*, files: dict[str, str], modified: dict[str, str | None], now: datetime | None = None) -> dict:
    stamped = common.stamp(now)
    categories = {}
    newest = None
    for kind, category in FILES.items():
        statewide, counties, compiled = parse(files[kind])
        newest = compiled if newest is None or compiled > newest else newest
        categories[category] = {"snapshotDate": compiled.date().isoformat(), "asOf": compiled.astimezone(ZoneInfo("UTC")).isoformat(), "statewide": statewide, "counties": counties,
                                "definition": DEFINITIONS[category]}
    as_of = newest.astimezone(ZoneInfo("UTC")).isoformat()
    return {"builtAt": stamped, "source": SOURCE, "states": {"FL": {"asOf": as_of, "asOfDate": newest.date().isoformat(), "checkedAt": stamped, "status": "ok", "sourceModified": modified,
                                                                     "categories": categories}}, "report": {"fresh": ["FL"], "failed": []}}


def main(path: Path = OUT, only: Iterable[str] | None = None, *, get=None, get_head=None, now: datetime | None = None) -> dict:
    import requests

    get = get or requests.get
    get_head = get_head or requests.head
    old = common.previous(path)
    page = common.fetch_text(PAGE, get=get)
    urls = discover(page)
    modified = {kind: common.head(url, get_head=get_head) for kind, url in urls.items()}
    old_state = (old.get("states") or {}).get("FL") or {}
    if old_state and old_state.get("sourceModified") == modified and all(modified.values()):
        stamped = common.stamp(now)
        old["states"]["FL"] = {**old_state, "checkedAt": stamped, "status": "ok"}
        old["builtAt"], old["report"] = stamped, {"fresh": [], "failed": []}
        common.write(path, old)
        return old
    files = {kind: common.fetch_text(url, get=get) for kind, url in urls.items()}
    data = build(files=files, modified=modified, now=now)
    common.write(path, data)
    return data


if __name__ == "__main__":
    result = main()
    fl = result["states"]["FL"]
    print(f"wrote {OUT}: asOf {fl['asOf']}, " + ", ".join(f"{c} {sum(b['statewide'].values()):,}" for c, b in fl["categories"].items()))
