"""North Carolina State Board of Elections: the official daily absentee/early-voting counts for the 3 November 2026 general election (improvements.txt, stage C).

Discovery: https://www.ncsbe.gov/results-data/absentee-and-provisional-data lists, per election, "Absentee Counts Statewide (CSV)" and "Absentee Counts by County (CSV)" on the board's own S3 bucket
(https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/...). The page says they refresh daily with the prior day's early-voting additions; each file carries a Last-Modified header. The adapter
reads the page, requires the 2026-11-03 links to be there, then HEADs each CSV and downloads only a file whose Last-Modified moved.

Definition (verified 2026-10-26): each row is a count of ballots CAST (accepted mail/absentee ballots and one-stop in-person early votes) by request type, the voter's registered party, gender, race
and ethnicity -- the statewide total (1,583,181) equals the sum of the rows and NBC's and civicAPI's NC figure. `abs_request_type` EARLY VOTING / ONE-STOP is in-person early voting; CIVILIAN,
OVERSEAS and MILITARY are mail (including UOCAVA). The count column's header is literally "0" in the file, so it is read as the LAST column. These are ballots by registered party and by the
demographics on the voter's record -- not votes for anyone, and "UNDESIGNATED" is published as such, never redistributed. Detailed absentee request data carries release restrictions on the page and
is not used; no voter-level file is downloaded.

Run: python -m ingestion.official_nc_early_vote
"""
from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterable

from ingestion import official_early_vote as common

OUT = common.STATIC / "early_vote_official_nc.json"
PAGE = "https://www.ncsbe.gov/results-data/absentee-and-provisional-data"
ELECTION = "2026_11_03"
STATE_FILE, COUNTY_FILE = f"absentee_counts_state_{ELECTION.replace('_', '')}.csv", f"absentee_counts_county_{ELECTION.replace('_', '')}.csv"
SOURCE = {"name": "North Carolina State Board of Elections -- absentee counts", "url": PAGE, "authority": "official"}
PARTY_LABELS = {"DEM": "Democratic", "REP": "Republican", "UNA": "No Party Affiliation"}      # every other party code (LIB, GRE, CST, JFA, NLB, WTP, ...) is "Other"
IN_PERSON = {"EARLY VOTING", "ONE-STOP"}
MAIL = {"CIVILIAN", "OVERSEAS", "MILITARY"}
DEFINITIONS = {
    "returned": "Mail/absentee ballots accepted and counted as cast (civilian, military and overseas), by registered party.",
    "inperson": "In-person early voting (one-stop) ballots cast, by registered party.",
}


def discover(page_html: str) -> dict[str, str]:
    """The two CSV URLs for the 2026-11-03 election from the live page; raises if the page no longer lists them (never a guessed endpoint)."""
    urls = {}
    for name in (STATE_FILE, COUNTY_FILE):
        match = re.search(rf'href="(https://s3\.amazonaws\.com/dl\.ncsbe\.gov/ENRS/{ELECTION}/{re.escape(name)})"', page_html)
        if not match:
            raise common.OfficialSourceError(f"the NC page no longer lists {name}")
        urls[name] = match.group(1)
    return urls


def _party(code: str) -> str:
    return PARTY_LABELS.get((code or "").strip().upper(), "Other")


def _category(request_type: str) -> str | None:
    kind = (request_type or "").strip().upper()
    return "inperson" if kind in IN_PERSON else "returned" if kind in MAIL else None


def parse_rows(lines: Iterable[str], *, county_column: bool) -> tuple[dict, dict, dict]:
    """(statewide {category: {party: n}}, counties {name: {category: {party: n}}}, demographics {gender|race|ethnicity: {label: n}}) from one counts CSV."""
    reader = csv.reader(lines)
    header = next(reader)
    offset = 1 if county_column else 0
    if header[offset:offset + 5] != ["abs_request_type", "party_cd", "gender", "race", "ethnicity"]:
        raise common.OfficialSourceError(f"unexpected NC columns: {header}")
    state: dict[str, Counter] = defaultdict(Counter)
    counties: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    demo: dict[str, Counter] = {"gender": Counter(), "race": Counter(), "ethnicity": Counter()}
    for row in reader:
        if len(row) < offset + 6:
            continue
        try:
            count = int(row[-1] or 0)
        except ValueError:
            raise common.OfficialSourceError(f"non-numeric NC count: {row[-1]!r}") from None
        category = _category(row[offset])
        if category is None and count > 0:
            raise common.OfficialSourceError(f"unknown NC request type {row[offset]!r}")
        if category is not None and county_column:
            counties[row[0].strip()][category]                    # every county the file lists is registered, even with all-zero rows: the file states those zeros, they are not missing
        if count <= 0 or category is None:
            continue
        party = _party(row[offset + 1])
        state[category][party] += count
        if county_column:
            counties[row[0].strip()][category][party] += count
        else:
            demo["gender"][row[offset + 2].strip() or "UNDESIGNATED"] += count
            demo["race"][row[offset + 3].strip() or "UNDESIGNATED"] += count
            demo["ethnicity"][row[offset + 4].strip() or "UNDESIGNATED"] += count
    return ({c: dict(v) for c, v in state.items()}, {name: {c: dict(v) for c, v in cats.items()} for name, cats in counties.items()}, {k: dict(v) for k, v in demo.items()})


def parse_county_gender(lines: Iterable[str]) -> dict[str, dict[str, int]]:
    """{county: {gender label: ballots cast}} from the by-county counts CSV (same rows and categories as parse_rows, split by the voter's gender). The county file has no age column: NC publishes
    gender (and race / ethnicity) by county, not age."""
    reader = csv.reader(lines)
    header = next(reader)
    if header[:6] != ["county_name", "abs_request_type", "party_cd", "gender", "race", "ethnicity"]:
        raise common.OfficialSourceError(f"unexpected NC county columns: {header}")
    out: dict[str, Counter] = defaultdict(Counter)
    for row in reader:
        if len(row) < 7:
            continue
        try:
            count = int(row[-1] or 0)
        except ValueError:
            raise common.OfficialSourceError(f"non-numeric NC count: {row[-1]!r}") from None
        if count > 0 and _category(row[1]) is not None:
            out[row[0].strip()][row[3].strip() or "UNDESIGNATED"] += count
    return {county: dict(split) for county, split in out.items()}


def validate(statewide: dict, counties: dict, demographics: dict) -> None:
    """The statewide file's totals must equal the sum of the county file, and each demographic split must add up to the statewide total (no double counting, no truncation)."""
    for category, parties in statewide.items():
        county_sum = sum(sum(cats.get(category, {}).values()) for cats in counties.values())
        total = sum(parties.values())
        if county_sum != total:
            raise common.OfficialSourceError(f"NC {category}: county rows add to {county_sum:,} but the statewide file says {total:,}")
    grand = sum(sum(parties.values()) for parties in statewide.values())
    for name, split in demographics.items():
        if sum(split.values()) != grand:
            raise common.OfficialSourceError(f"NC {name} split adds to {sum(split.values()):,}, not {grand:,}")


def build(*, page_html: str, state_lines: Iterable[str], county_lines: Iterable[str], modified: dict[str, str | None], now: datetime | None = None) -> dict:
    statewide, _no_counties, demographics = parse_rows(state_lines, county_column=False)
    county_lines = list(county_lines)
    _unused, counties, _no_demo = parse_rows(county_lines, county_column=True)
    county_gender = parse_county_gender(county_lines)
    validate(statewide, counties, demographics)
    for name, split in county_gender.items():                    # a county's gender split must add up to that county's own party-split total
        own = sum(sum(cats.get(category, {}).values()) for category in statewide for cats in [counties.get(name, {})])
        if sum(split.values()) != own:
            raise common.OfficialSourceError(f"NC {name}: gender split adds to {sum(split.values()):,}, not {own:,}")
    stamped = common.stamp(now)
    as_of = _as_of(modified)
    categories = {}
    for category, parties in statewide.items():
        categories[category] = {
            "snapshotDate": as_of[:10], "asOf": as_of, "statewide": parties, "definition": DEFINITIONS[category],
            # a county absent from a category's rows contributes nothing to it: validate() proved the county rows add up to the statewide total, so the missing ones are zeros, not gaps
            "counties": {name: cats.get(category, {}) for name, cats in counties.items()},
        }
    return {"builtAt": stamped, "source": SOURCE, "states": {"NC": {"asOf": as_of, "asOfDate": as_of[:10], "checkedAt": stamped, "status": "ok", "sourceModified": modified, "categories": categories,
                                                                     "demographics": {"basis": "ballots cast, by the demographics on the voter's record (undesignated shown as published)", **demographics,
                                                                                      "byCounty": {"gender": county_gender}}}},
            "report": {"fresh": ["NC"], "failed": []}}


def _as_of(modified: dict[str, str | None]) -> str:
    """The newest Last-Modified of the two files, as UTC ISO text (the published-at of the data)."""
    stamps = []
    for value in modified.values():
        if value:
            try:
                parsed = parsedate_to_datetime(value)
                stamps.append(parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc))
            except (TypeError, ValueError):
                continue
    if not stamps:
        raise common.OfficialSourceError("the NC files gave no Last-Modified date")
    return max(stamps).astimezone(timezone.utc).isoformat()


def main(path: Path = OUT, only: Iterable[str] | None = None, *, get=None, get_head=None, now: datetime | None = None) -> dict:
    import requests

    get = get or requests.get
    get_head = get_head or requests.head
    old = common.previous(path)
    page = common.fetch_text(PAGE, get=get)
    urls = discover(page)
    modified = {name: common.head(url, get_head=get_head) for name, url in urls.items()}
    old_state = (old.get("states") or {}).get("NC") or {}
    if old_state and old_state.get("sourceModified") == modified and all(modified.values()) and (old_state.get("demographics") or {}).get("byCounty"):
        stamped = common.stamp(now)                                      # nothing new published: no download, only the check time moves
        old["states"]["NC"] = {**old_state, "checkedAt": stamped, "status": "ok"}
        old["builtAt"], old["report"] = stamped, {"fresh": [], "failed": []}
        common.write(path, old)
        return old
    data = build(page_html=page, state_lines=common.fetch_lines(urls[STATE_FILE], get=get), county_lines=common.fetch_lines(urls[COUNTY_FILE], get=get), modified=modified, now=now)
    common.write(path, data)
    return data


if __name__ == "__main__":
    result = main()
    nc = result["states"]["NC"]
    print(f"wrote {OUT}: asOf {nc['asOf']}, " + ", ".join(f"{c} {sum(b['statewide'].values()):,}" for c, b in nc["categories"].items()))
