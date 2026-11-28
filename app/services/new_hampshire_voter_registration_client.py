"""Client for New Hampshire's real "Party Registration History 1970-2026"
report (sos.nh.gov) -- the state's own real town/ward-level party
registration breakdown, not a statewide-only figure.

Real page: https://www.sos.nh.gov/party-registration-history-1970-2026
Its body is a real table, one row per report date, each linking a real
per-town/per-ward .xlsx workbook for that date (confirmed live
2026-09-06). Real observed publication dates across 2023-2026: Feb 3/4,
May 4/5, Aug 3/5, Nov 1/3 -- a real, roughly quarterly cadence this module
discovers from the page itself rather than a fixed calendar rule this app
invents (see app/services/voter_registration_updater.py, which uses this
observed pattern to decide how often to re-check for a newer report).

Reuses new_hampshire_client's real HEADERS/BASE_URL and its hand-verified
_TOWN_NAME_ALIASES (this app's one real, confirmed mapping from sos.nh.gov's
own North Country grant/purchase/location spellings to this app's seeded
County.name) -- the same real access requirements (Akamai bot-management
needs a full real browser header set; a downloaded file additionally needs
a real Referer) and the same real place names apply to this report as to
the election-results workbooks that module already handles.

Real workbook shape (confirmed live against the report dated August 3,
2026): a single sheet ("Table 1") with columns Ward/District, County, DEM,
REP, UND, Total. Every town has one row per ward (ward 0 for a town with
no wards) followed by a real "TOTAL {TOWN NAME}" row -- this module reads
ONLY the "TOTAL " rows (already the real town/city-level aggregate sos.nh.gov
itself computes, matching this app's own County granularity of one row per
whole town/city, never per ward) rather than re-summing wards itself.
UND already includes every non-major-party registration (Libertarian
included) -- confirmed live: DEM + REP + UND == Total for every real row,
so it maps directly to CountyVoterRegistration's own "everyone but the two
major parties" convention with no further splitting needed.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass
from datetime import date

import httpx
import openpyxl
from bs4 import BeautifulSoup

from app.services.new_hampshire_client import BASE_URL, HEADERS, _TOWN_NAME_ALIASES

PARTY_REGISTRATION_PAGE_URL = f"{BASE_URL}/party-registration-history-1970-2026"


@dataclass(frozen=True)
class PartyRegistrationReport:
    as_of_date: date
    url: str  # absolute URL to the real .xlsx workbook


async def fetch_page_html(client: httpx.AsyncClient) -> str | None:
    resp = await client.get(PARTY_REGISTRATION_PAGE_URL, headers=HEADERS)
    if resp.status_code in (403, 404):
        return None  # not reachable right now -- never an error, never fabricated
    resp.raise_for_status()
    return resp.text


async def fetch_workbook_bytes(client: httpx.AsyncClient, url: str) -> bytes | None:
    headers = {**HEADERS, "Sec-Fetch-Site": "same-origin", "Referer": PARTY_REGISTRATION_PAGE_URL}
    resp = await client.get(url, headers=headers)
    if resp.status_code in (403, 404):
        return None
    resp.raise_for_status()
    return resp.content


_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_DATE_LINK_RE = re.compile(r"^\s*(\w+)\s+(\d{1,2}),\s*(\d{4})\s*$")


def _parse_link_date(text: str) -> date | None:
    m = _DATE_LINK_RE.match(text)
    if not m:
        return None
    month = _MONTHS.get(m.group(1).strip().lower())
    if month is None:
        return None
    return date(int(m.group(3)), month, int(m.group(2)))


def find_all_reports(html: str) -> list[PartyRegistrationReport]:
    """Every real dated report linked on the page, in whatever order the
    page itself lists them -- callers pick the one they want (see
    find_latest_report) rather than trusting DOM order to mean anything."""
    soup = BeautifulSoup(html, "html.parser")
    reports: list[PartyRegistrationReport] = []
    for a in soup.find_all("a", href=True):
        as_of = _parse_link_date(a.get_text())
        if as_of is None:
            continue
        href = a["href"]
        url = href if href.startswith("http") else f"{BASE_URL}{href}"
        reports.append(PartyRegistrationReport(as_of_date=as_of, url=url))
    return reports


def find_latest_report(html: str) -> PartyRegistrationReport | None:
    reports = find_all_reports(html)
    if not reports:
        return None
    return max(reports, key=lambda r: r.as_of_date)


@dataclass(frozen=True)
class TownRegistration:
    raw_label: str  # original ALL-CAPS "TOTAL {TOWN}" label, minus the "TOTAL " prefix -- kept for diagnostics
    matched_county_name: str | None  # this app's real County.name, or None if genuinely unmatched
    dem: int
    rep: int
    other: int  # real UND total (already includes Libertarian/every other non-major-party registration)
    total: int


def _matched_name(raw_label: str, county_names_by_upper: dict[str, str]) -> str | None:
    """raw_label is ALL CAPS (the workbook's own case); _TOWN_NAME_ALIASES'
    keys/values are the election-results client's own mixed-case spellings
    -- matched case-insensitively both ways so the exact same real,
    hand-verified alias table works for this report's different casing
    without duplicating it."""
    label_upper = raw_label.strip().upper()
    for alias_key, real_name in _TOWN_NAME_ALIASES.items():
        if alias_key.strip().upper() == label_upper:
            return county_names_by_upper.get(real_name.upper())
    return county_names_by_upper.get(label_upper)


def parse_workbook(xlsx_bytes: bytes, county_names_by_upper: dict[str, str]) -> list[TownRegistration]:
    """Every real "TOTAL {TOWN}" row in the workbook's one sheet, matched
    against county_names_by_upper (caller-supplied: {C.name.upper(): C.name}
    for every real County row in NH) via _matched_name. A handful of NH's
    real, sparsely-populated North Country grants/purchases/locations
    (confirmed live: 16 of NH's 259 real towns) simply have no row in this
    report at all -- sos.nh.gov's own real report doesn't track them,
    presumably because they have no local voter-registration infrastructure
    to report from; this is a genuine, disclosed gap for those towns, not
    something this parser can recover.
    """
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    ws = wb[wb.sheetnames[0]]
    out: list[TownRegistration] = []
    for row in ws.iter_rows(values_only=True):
        label = row[0]
        if not label or not isinstance(label, str) or not label.strip().upper().startswith("TOTAL "):
            continue
        raw_label = label.strip()[len("TOTAL "):]
        dem, rep, other, total = row[2], row[3], row[4], row[5]
        if not all(isinstance(v, (int, float)) for v in (dem, rep, other, total)):
            continue  # a real malformed/repeated-header row -- skip rather than guess
        out.append(TownRegistration(
            raw_label=raw_label,
            matched_county_name=_matched_name(raw_label, county_names_by_upper),
            dem=int(dem), rep=int(rep), other=int(other), total=int(total),
        ))
    return out
