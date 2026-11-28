"""North Carolina State Board of Elections results adapter (improvements.txt 2026-10-22 plan, Stage C).

Source: NCSBE's public precinct results download -- https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/results_pct_20261103.zip, one tab-separated member with a row per
county / precinct / contest / choice and the columns Election Day, Early Voting, Absentee by Mail, Provisional and Total Votes. County-level detail is therefore REAL (100
counties), and for a contest that covers only part of a county (a US House or legislative district) the county rows are that contest's own part of the county, never the
county's whole vote. Verified 2026-10-22 as the official EMPTY general structure (every vote 0, file dated before election night); NCSBE replaces it under the same name.

What this file does NOT say: how many precincts have reported. Reporting is therefore expressed on the one basis the file supports -- COUNTIES with any votes in the contest /
counties in the contest (REPORTING_BASIS_COUNTIES) -- and is never presented as precinct progress. The result is never marked final (certification is separate). A contest
whose total is still zero returns no records at all (no votes published is not a published zero). Multi-seat contests are not represented (unsupported, returns None).
Update cadence on election night is about every 5-10 minutes (NCSBE's description), so the parsed file is cached for 4 minutes and revalidated with If-None-Match.
"""
from __future__ import annotations

import asyncio
import csv
import io
import re
import time
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.models.election import County, ElectionType, OfficeType, Race
from app.services.results_provider import REPORTING_BASIS_COUNTIES, RaceResultRecord, ResultsProvider
from app.services.source_fetch import SourcePolicy

RESULTS_URL = "https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/results_pct_20261103.zip"
ELECTION_DATE = date(2026, 11, 3)
NC_FIPS = "37"
POLICY = SourcePolicy(["s3.amazonaws.com"])
MAX_DOWNLOAD = 50 * 1024 * 1024
MAX_UNCOMPRESSED = 200 * 1024 * 1024
REQUIRED_COLUMNS = ("County", "Election Date", "Precinct", "Contest Name", "Choice", "Choice Party", "Vote For", "Election Day", "Early Voting", "Absentee by Mail", "Provisional", "Total Votes")
METHOD_COLUMNS = {"Election Day": "election_day", "Early Voting": "early_voting", "Absentee by Mail": "absentee_mail", "Provisional": "provisional"}

# Reviewed mapping of the three statewide constitutional amendments (file contest title -> the app's BALLOT_MEASURE Office.district) and of the file's For/Against to the app's
# Yes/No choices. Contest names are never matched by similarity.
BALLOT_MEASURES = {
    "CONSTITUTIONAL AMENDMENT - REQUIRE PHOTO ID FOR VOTING": "Voter ID Amendment (SB 921)",
    "CONSTITUTIONAL AMENDMENT - MAXIMUM INCOME TAX RATE OF 3.5%": "Income Tax Cap Amendment (SB 1080)",
    "CONSTITUTIONAL AMENDMENT - PROPERTY TAX LEVY LIMIT": "Property Tax Levy Limit Amendment (HB 1089)",
}
MEASURE_CHOICES = {"For": "For", "Against": "Against"}  # the ballot's own wording (the measure's candidates are named For/Against; they were Yes/No before 2026-11-03)


@dataclass
class Tally:
    total: int = 0
    methods: dict = field(default_factory=lambda: {v: 0 for v in METHOD_COLUMNS.values()})


@dataclass
class Contest:
    name: str
    vote_for: int
    # (choice name, party) -> county name (as in the file) -> Tally
    choices: dict = field(default_factory=dict)
    counties: set = field(default_factory=set)

    def contest_total(self) -> int:
        return sum(t.total for by_county in self.choices.values() for t in by_county.values())


@dataclass
class ParsedFile:
    contests: dict
    election_dates: set
    rows: int


def norm_county(name: str) -> str:
    """Exact, reviewed normalization of NC county names: case and punctuation only (verified 100/100 unique against the app's County rows)."""
    return re.sub(r"[.']", "", name.strip().lower())


def parse_precinct_zip(payload: bytes) -> ParsedFile:
    """One bounded pass over the file. Raises ValueError for anything unsafe or unexpected (several members, oversized, missing columns)."""
    archive = zipfile.ZipFile(io.BytesIO(payload))
    members = [i for i in archive.infolist() if not i.is_dir()]
    if len(members) != 1:
        raise ValueError(f"expected exactly one data file, found {len(members)}")
    member = members[0]
    if member.file_size > MAX_UNCOMPRESSED or "/" in member.filename or ".." in member.filename or "\\" in member.filename:
        raise ValueError(f"unsafe or oversized archive member {member.filename!r}")
    # Streamed row by row: the ~14 MB text member is never held as bytes + str + StringIO at once (that chain peaked about 80 MB above baseline).
    with archive.open(member) as stream:
        return _parse_rows(csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig", newline=""), delimiter="\t"))


def _parse_rows(reader) -> ParsedFile:
    missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f"result file is missing columns {missing}")
    contests: dict[str, Contest] = {}
    dates: set[str] = set()
    rows = 0
    for row in reader:
        rows += 1
        dates.add(row["Election Date"])
        contest = contests.get(row["Contest Name"])
        if contest is None:
            contest = contests[row["Contest Name"]] = Contest(row["Contest Name"], int(row["Vote For"] or 1))
        county = row["County"]
        contest.counties.add(county)
        tally = contest.choices.setdefault((row["Choice"], row["Choice Party"].strip()), {}).setdefault(county, Tally())
        tally.total += _int(row["Total Votes"])
        for column, key in METHOD_COLUMNS.items():
            tally.methods[key] += _int(row[column])
    return ParsedFile(contests, dates, rows)


def _int(value: str) -> int:
    value = (value or "").strip()
    return int(value) if value.isdigit() else 0


def contest_name_for(office_type: OfficeType, district: str | None) -> str | None:
    """The file's contest title for an app Office, or None when the file has no such contest / the office is not supported."""
    if office_type == OfficeType.SENATE:
        return "US SENATE"
    if office_type == OfficeType.HOUSE and district and district.isdigit():
        return f"US HOUSE OF REPRESENTATIVES DISTRICT {int(district):02d}"
    if office_type == OfficeType.STATE_LEG_LOWER and district and district.isdigit():
        return f"NC HOUSE OF REPRESENTATIVES DISTRICT {int(district):03d}"
    if office_type == OfficeType.STATE_LEG_UPPER and district and district.isdigit():
        return f"NC STATE SENATE DISTRICT {int(district):02d}"
    if office_type == OfficeType.BALLOT_MEASURE:
        for title, app_district in BALLOT_MEASURES.items():
            if app_district == district:
                return title
    return None


def contest_to_records(contest: Contest, counties_by_norm_name: dict[str, str], *, now: datetime, published_at: datetime | None, measure: bool = False) -> list[RaceResultRecord]:
    """Statewide(/district) rows and real per-county rows for one parsed contest. Returns [] while the contest total is zero or the contest is multi-seat."""
    if contest.vote_for != 1 or contest.contest_total() == 0:
        return []
    records: list[RaceResultRecord] = []
    counties_in_contest = len(contest.counties)
    county_totals = {county: sum(by[county].total for by in contest.choices.values() if county in by) for county in contest.counties}
    counties_with_votes = sum(1 for t in county_totals.values() if t > 0)
    total = contest.contest_total()
    for (choice, party), by_county in contest.choices.items():
        candidate_id = MEASURE_CHOICES.get(choice, choice) if measure else choice
        votes = sum(t.total for t in by_county.values())
        records.append(RaceResultRecord(
            candidate_external_id=candidate_id, county_fips=None, votes=votes, vote_pct=votes / total, pct_reporting=counties_with_votes / counties_in_contest,
            is_final=False, timestamp=now, reporting_basis=REPORTING_BASIS_COUNTIES, source_published_at=published_at,
        ))
        for county, tally in by_county.items():
            fips = counties_by_norm_name.get(norm_county(county))
            if fips is None:
                continue                                                    # a county name the app has no exact row for: recorded by the caller's coverage check, never guessed
            county_total = county_totals[county]
            records.append(RaceResultRecord(
                candidate_external_id=candidate_id, county_fips=fips, votes=tally.total, vote_pct=(tally.total / county_total) if county_total else 0.0,
                pct_reporting=1.0 if county_total > 0 else 0.0, is_final=False, timestamp=now, reporting_basis=REPORTING_BASIS_COUNTIES, source_published_at=published_at,
            ))
    return records


class NcsbeResultsProvider(ResultsProvider):
    """Results provider over the NCSBE precinct download. One fetch serves every race (the parsed file is cached and revalidated by ETag); parsing runs off the event loop."""

    STATE_FIPS_COVERAGE = frozenset({NC_FIPS})
    CACHE_TTL_SECONDS = 240.0
    GENERAL_ELECTION_READY = True                      # serves only the 2026-11-03 general (fetch_results refuses any other race date)

    def state_legislative_states(self) -> frozenset[str]:
        return frozenset({NC_FIPS})                       # NC House / NC Senate contests are mapped (contest_name_for) and verified to exist in the file

    def __init__(self, session_factory=None, http_client: httpx.AsyncClient | None = None, url: str = RESULTS_URL):
        self.session_factory = session_factory
        self._http_client = http_client
        self.url = POLICY.check(url)
        self._parsed: ParsedFile | None = None
        self._etag: str | None = None
        self._published_at: datetime | None = None
        self._fetched_at = 0.0
        self._lock = asyncio.Lock()
        self._counties: dict[str, str] | None = None
        self.downloads = 0

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(60.0), follow_redirects=False)
            self._owns_http_client = True
        return self._http_client

    def _county_map(self) -> dict[str, str]:
        if self._counties is None:
            self._counties = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).filter(County.state_fips == NC_FIPS).all():
                        self._counties[norm_county(re.sub(r" county$", "", county.name, flags=re.IGNORECASE))] = county.fips
                finally:
                    db.close()
        return self._counties

    async def _file(self) -> ParsedFile:
        async with self._lock:                                              # single flight: concurrent races share one download/parse
            if self._parsed is not None and time.monotonic() - self._fetched_at < self.CACHE_TTL_SECONDS:
                return self._parsed
            headers = {"If-None-Match": self._etag} if self._etag and self._parsed is not None else {}
            response = await self._client().get(self.url, headers=headers)
            if response.status_code == 304 and self._parsed is not None:
                self._fetched_at = time.monotonic()
                return self._parsed
            response.raise_for_status()
            if len(response.content) > MAX_DOWNLOAD:
                raise ValueError("NCSBE download larger than the safety limit")
            self.downloads += 1
            self._parsed = await asyncio.to_thread(parse_precinct_zip, response.content)
            self._etag = response.headers.get("etag")
            modified = response.headers.get("last-modified")
            self._published_at = parsedate_to_datetime(modified).astimezone(timezone.utc) if modified else None
            self._fetched_at = time.monotonic()
            return self._parsed

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != NC_FIPS or race.election_type != ElectionType.GENERAL or race.election_date != ELECTION_DATE:
            return None
        name = contest_name_for(race.office.type, race.office.district)
        if name is None:
            return None
        parsed = await self._file()
        if parsed.election_dates != {ELECTION_DATE.strftime("%m/%d/%Y")}:
            return None                                                     # a file for another election is never read as this one
        contest = parsed.contests.get(name)
        if contest is None:
            return None
        records = contest_to_records(contest, self._county_map(), now=datetime.now(timezone.utc), published_at=self._published_at, measure=race.office.type == OfficeType.BALLOT_MEASURE)
        return records or None
