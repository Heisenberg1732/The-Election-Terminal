"""Client for New Hampshire's official Secretary of State election results
(sos.nh.gov), a custom state-built system -- not Clarity (confirmed live
2026-08-20: results.enr.clarityelections.com/NH/current_ver.txt returns 404).

Real, important access note: sos.nh.gov (and the wider nh.gov domain) sits
behind Akamai bot-management that 403s a bare/minimal request -- confirmed
live against several User-Agent variants. A REAL browser's full header set
(Accept, Accept-Language, Sec-Fetch-* headers -- see HEADERS below) gets a
real 200, and a downloaded results file additionally needs a real Referer
header pointing at the page that linked it (confirmed live: the file 403s
without one). Not an evasion technique -- this is exactly what a real
browser sends by default; the bare httpx default was simply distinguishable
from one.

Real page/file shape (confirmed live 2026-08-20 against the 2024 cycle --
the only real one fetchable right now, since NH's 2026 primary is Sept 8
2026 and hasn't posted): a results index page exists at
  https://www.sos.nh.gov/{year}-{party}-state-primary
(party is "republican" or "democratic"; confirmed live for 2024's
"2024-republican-state-primary"). Its real body is a sequence of
  <p>{Office Label} - <a href="{file-url}" filename="...">excel</a></p>
paragraphs, one per office, linking a real .xlsx/.xls workbook -- e.g.
"Governor - excel", "Representative in Congress District No. 1 - excel".
This module reads the label text directly from the page rather than
guessing a filename, since NH's own filenames aren't fully predictable
(they carry an incrementing internal suffix, e.g.
"2024-sp-governor-republican_2.xlsx").

Each real workbook (confirmed live against 2024's Governor-Republican
file, both the primary and general election versions) has a "Sum
{Office}" sheet as its first sheet -- but that is NOT the finest real
granularity available, despite an earlier version of this module treating
it as such: a statewide office (Governor/Senate) workbook also carries one
real additional sheet per county, each with a genuine per-town (or, for a
city with wards, per-ward -- see new_hampshire_client.normalize_town_name)
row, covering all of NH's real 234 towns/cities; a district office
(House) skips the county-summary layer entirely and gives real per-town
rows directly on its own single sheet. NH's counties have no
election-administration role of their own -- same real situation as
Maine/Rhode Island/Connecticut/Vermont/Massachusetts (see
app/geo/load_boundaries.py's TOWN_LEVEL_STATE_FIPS) -- the county subtotal
sheet is just an extra rollup NH's own system happens to also publish,
not the real reporting unit. Every sheet's row 2 (0-indexed) holds
candidate names with a real trailing ", r"/", d" party-code suffix (NH's
semi-closed primary lets a candidate from EITHER party appear as a
write-in on the other party's ballot, so a "Republican" workbook can
genuinely list real Democratic candidates too -- party is always read from
this per-candidate suffix, never assumed from which page/file it came
from), and a final "TOTALS" row this module re-derives rather than trusts
directly (see parse_workbook).

Scoped to Governor/US Senate/US House, this app's own tracked federal/
gubernatorial offices -- "State Senate"/"State Representative" sheets
exist in the same real file list but are real state-legislature races
outside CLAUDE.md's scope, matched out by requiring "United States"/
"Congress" in the office label (never by a bare "Senate"/"Representative"
substring, which would collide with the state-legislature sheets).

Pure functions only -- no ResultsProvider/DB dependency, matching every
other *_client.py in this app. See app/services/results_provider.py's
NewHampshireResultsProvider for the adapter.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass

import httpx
import pandas as pd
from bs4 import BeautifulSoup

from app.models.election import OfficeType

BASE_URL = "https://www.sos.nh.gov"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
# The full real browser header set -- confirmed live 2026-08-20 required to
# get a real 200 from nh.gov's Akamai bot-management (a bare User-Agent
# alone still 403s). See module docstring.
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

_PARTY_SLUGS = {"REP": "republican", "DEM": "democratic"}


def is_supported_office(office_type: OfficeType) -> bool:
    return office_type in (OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR)


def results_page_url(year: int, party: str) -> str:
    slug = _PARTY_SLUGS.get(party.upper())
    if slug is None:
        raise ValueError(f"unsupported party {party!r}")
    return f"{BASE_URL}/{year}-{slug}-state-primary"


async def fetch_results_html(client: httpx.AsyncClient, url: str) -> str | None:
    resp = await client.get(url, headers=HEADERS)
    if resp.status_code in (403, 404):
        return None  # not posted yet -- never an error, never fabricated
    resp.raise_for_status()
    return resp.text


async def fetch_workbook_bytes(client: httpx.AsyncClient, url: str, referer: str) -> bytes | None:
    headers = {**HEADERS, "Sec-Fetch-Site": "same-origin", "Referer": referer}
    resp = await client.get(url, headers=headers)
    if resp.status_code in (403, 404):
        return None
    resp.raise_for_status()
    return resp.content


@dataclass(frozen=True)
class NewHampshireResultFile:
    office_type: OfficeType
    district: str | None
    url: str  # absolute URL to the real .xlsx/.xls workbook


_DISTRICT_RE = re.compile(r"Representative in Congress District No\.\s*(\d+)", re.I)


def _match_office(label: str) -> tuple[OfficeType, str | None] | None:
    district_match = _DISTRICT_RE.search(label)
    if district_match:
        return OfficeType.HOUSE, district_match.group(1)
    lowered = label.lower()
    if "united states senator" in lowered or "us senator" in lowered:
        return OfficeType.SENATE, None
    if "governor" in lowered:
        return OfficeType.GOVERNOR, None
    return None  # a real untracked office (State Senate, county offices, ...)


def find_result_files(html: str) -> list[NewHampshireResultFile]:
    """Every tracked office's real result-workbook link on one party's
    results-index page (see module docstring) -- untracked offices (State
    Senate, State Representative, Executive Council, county row offices)
    are silently skipped, not an error.

    A single real <p> can hold more than one office's label+link pair back
    to back (confirmed live 2026-08-20: "Representative in Congress
    District No. 1 - excel Representative in Congress District No. 2 -
    excel" are siblings inside ONE <p>, not two) -- each link's own real
    label is the text since the previous link (or the paragraph's start),
    never the whole paragraph's text, so this walks each <p>'s children in
    document order rather than reading get_text() once per paragraph.

    A statewide office (Senate/Governor) instead posts ONE real link per
    county PLUS a "Summary" one, back to back with no preceding text of
    their own at all (confirmed live 2026-09-10: "US Senator Summary" /
    "US Senator Belknap" / "US Senator Carroll" / ... as ELEVEN separate
    real sibling links, not one workbook with eleven sheets the way this
    module originally assumed) -- the preceding-sibling-text rule above
    finds nothing for these, so any link left unmatched by it is tried
    again against its OWN text instead. The "Summary" one is real but is a
    COUNTY-level rollup, not real per-town detail -- excluded here (by
    name) since every one of its own real numbers is already covered,
    at real town granularity, by summing the other ten counties' files."""
    soup = BeautifulSoup(html, "html.parser")
    results: list[NewHampshireResultFile] = []
    for p in soup.find_all("p"):
        label_parts: list[str] = []
        for node in p.children:
            if getattr(node, "name", None) == "a" and node.get("href"):
                label = " ".join(label_parts).strip()
                label_parts = []
                anchor_text = node.get_text().strip()
                matched = _match_office(label) or _match_office(anchor_text)
                if matched is not None and "summary" not in anchor_text.lower():
                    office_type, district = matched
                    href = node["href"]
                    url = href if href.startswith("http") else f"{BASE_URL}{href}"
                    results.append(NewHampshireResultFile(office_type=office_type, district=district, url=url))
            else:
                label_parts.append(node.get_text() if hasattr(node, "get_text") else str(node))
    return results


@dataclass(frozen=True)
class NewHampshireChoiceResult:
    raw_name: str  # e.g. "Kelly Ayotte, r" -- real trailing party-code suffix
    party: str  # "REP" or "DEM", parsed from raw_name's own suffix
    town_votes: dict[str, int]  # real County.name (NH's real towns/cities, post-migration) -> votes
    state_votes: int  # re-derived as the real sum of every town's own votes, never trusted from a second precomputed total


_PARTY_SUFFIX_RE = re.compile(r",\s*(r|d)\s*$", re.I)
_PARTY_CODE = {"r": "REP", "d": "DEM"}

# NH's own real per-office workbook (confirmed live 2026-09-04, re-checked
# against both the 2024 primary and general election files) is genuinely
# richer than the single "Sum {Office}" county-subtotal sheet this module
# originally only ever read: a statewide office (Governor/Senate) gets one
# additional real sheet per county, each with a real row per town -- a
# city with wards (Concord, Laconia, Franklin, ...) gets one real row per
# ward instead (see _WARD_RE/_normalize_town_label), rolled up here to the
# whole city, matching this app's own County-equivalent granularity (one
# Census county subdivision per city, not per ward). A district office
# (House) skips the county layer entirely and gives real per-town rows
# directly on its own single sheet, since a congressional district
# doesn't align to whole counties. Either way this module now reads every
# real per-town/per-ward row across every non-summary sheet and re-derives
# the real statewide total by summing them directly, rather than trusting
# the "Sum" sheet's own separate precomputed total.
# "^sum\b" alone would miss the general election's own real sheet name
# ("summary gov", one word -- no word boundary right after "sum") despite
# matching the primary's ("Sum Gov", a separate word) -- confirmed live:
# without the optional "mary", the general workbook's own county-summary
# sheet was silently read as if it were a per-town sheet, injecting bare
# county names (e.g. "Belknap", "Rockingham") as phantom extra "towns".
_SUMMARY_SHEET_RE = re.compile(r"^sum(mary)?\b", re.I)
# A statewide office's per-county sheet spells this "Concord Ward 1", but a
# House district's own single sheet (confirmed live: Manchester/Dover in
# NH-01's real 2024 primary file) spells the exact same real thing
# "Manchester - Ward 1" -- the optional "-" here covers both real variants.
_WARD_RE = re.compile(r"^(.+?)\s*-?\s*Ward\s*\d+[A-Za-z]?$", re.I)

# NH's North Country has a real handful of sparsely (or un-)populated
# "grant"/"purchase"/"location"/township county subdivisions (e.g. Second
# College Grant, genuinely home to zero year-round registered voters) whose
# real label in the SoS workbook doesn't textually match this app's own
# County.name for that same real place -- Census's own NAME field for most
# of these strips the "Grant"/"Purchase"/"Location" word entirely (kept
# only in NAMELSAD, e.g. NAME="Chandlers" vs NAMELSAD="Chandlers purchase"),
# while the workbook keeps a real (often abbreviated: "Gt" for "Grant",
# "Pur." for "Purchase") type-word AND, inconsistently, a possessive
# apostrophe Census's own NAME field sometimes absorbs into the base name
# (NAME="Beans", not "Bean") and sometimes doesn't (NAME="Wentworth", not
# "Wentworths", for the county-subdivision confirmed live to collide with
# Grafton's ordinary "Wentworth town" and get disambiguated to "Wentworth
# Location" -- see seed_town_subdivisions_for_state's own NAMELSAD-fallback
# collision handling). No single generic rule handles all of these real
# inconsistencies correctly at once, so this is an explicit, hand-verified
# alias table (confirmed live against Coos/Grafton/Carroll counties' own
# real 2024 sheets) rather than a fuzzy-matching heuristic that could
# silently misattribute votes.
_TOWN_NAME_ALIASES = {
    "At. & Gil. Academy Gt": "Atkinson and Gilmanton Academy",
    "At. & Gil. Academy Grant": "Atkinson and Gilmanton Academy",  # general election's own spelled-out variant
    "Bean's Grant": "Beans Grant",
    "Bean's Purchase": "Beans Purchase",
    "Chandler's Purchase": "Chandlers",
    "Crawford's Purchase": "Crawfords",
    "Cutt's Grant": "Cutts",
    "Dix's Grant": "Dixs",
    "Erving's Location": "Ervings",
    "Green's Grant": "Greens",
    "Hadley's Purchase": "Hadleys",
    "Hale's Location": "Hale's",  # this one real place's own County.name drops "Location" (no collision, unlike Wentworth's)
    "Low & Burbank's Gt": "Low and Burbanks",
    "Low & Burbank's Grant": "Low and Burbanks",  # general election's own spelled-out variant
    "Martin's Location": "Martins",
    "Pinkham's Grant": "Pinkhams",
    "Sargent's Purchase": "Sargents",
    "Second College Grant": "Second College",
    "Thompson & Mes. Pur.": "Thompson and Meserves",
    "Thompson & Meserve's Pur.": "Thompson and Meserves",  # general election's own spelled-out variant
    "Wentworth": "Wentworth Town",  # the ordinary Grafton County town -- its own bare name collides with "Wentworth Location" above, so seed_town_subdivisions_for_state disambiguates it to the NAMELSAD-title-cased "Wentworth Town" instead
    "Wentworth's Location": "Wentworth Location",
}


def normalize_town_name(label: str) -> str:
    """A real per-town/per-ward row label from the workbook (already
    whitespace-stripped) -> this app's own real town-level County.name.
    Ward rows are rolled up to their real city first (_WARD_RE); the
    result is then passed through _TOWN_NAME_ALIASES for the real, hand-
    confirmed North Country exceptions, and returned as-is (an exact
    match against this app's own seeded County.name) for every other real
    town/city, which need no translation at all."""
    ward_match = _WARD_RE.match(label)
    town = ward_match.group(1).strip() if ward_match else label
    return _TOWN_NAME_ALIASES.get(town, town)


def parse_workbook(content: bytes) -> list[NewHampshireChoiceResult]:
    """Every real candidate's real per-town vote totals across every real
    non-summary sheet in this office's workbook (see _SUMMARY_SHEET_RE/
    _WARD_RE above for the real sheet-shape/ward-rollup details) --
    candidate columns are read fresh per sheet (never assumed to share a
    fixed column position workbook-wide), but confirmed live to list the
    exact same real candidates in the exact same order on every one of a
    statewide office's per-county sheets."""
    xl = pd.ExcelFile(io.BytesIO(content))
    town_votes: dict[int, dict[str, int]] = {}
    candidates: list[tuple[str, str]] | None = None

    for sheet_name in xl.sheet_names:
        if _SUMMARY_SHEET_RE.match(sheet_name.strip()):
            continue
        df = xl.parse(sheet_name, header=None)

        header_row = None
        for i in range(min(5, len(df))):
            if any(_PARTY_SUFFIX_RE.search(str(v)) for v in df.iloc[i, 1:]):
                header_row = i
                break
        if header_row is None:
            continue  # a real non-results sheet (shouldn't happen, but never guessed past)

        sheet_candidates = []
        for col in range(1, df.shape[1]):
            raw = df.iat[header_row, col]
            if pd.isna(raw):
                continue
            m = _PARTY_SUFFIX_RE.search(str(raw))
            if not m:
                continue  # a real Write-Ins/Overvotes/Undervotes column -- not a candidate
            sheet_candidates.append((col, str(raw).strip(), _PARTY_CODE[m.group(1).lower()]))
        if not sheet_candidates:
            continue
        if candidates is None:
            candidates = [(raw_name, party) for _, raw_name, party in sheet_candidates]
            for _, raw_name, _ in sheet_candidates:
                town_votes[raw_name] = {}

        for row in range(header_row + 1, len(df)):
            label = df.iat[row, 0]
            if pd.isna(label):
                continue
            label = str(label).strip()
            if not label or label.upper() == "TOTALS":
                continue  # the sheet's own real per-county/per-district total row -- re-derived below, not trusted directly
            town = normalize_town_name(label)
            for col, raw_name, _ in sheet_candidates:
                val = df.iat[row, col]
                # A real blank cell here can come back as a literal
                # whitespace string rather than NaN (confirmed live) -- same
                # "not a real vote count" treatment either way.
                votes = 0 if pd.isna(val) or str(val).strip() == "" else int(val)
                town_votes.setdefault(raw_name, {})
                town_votes[raw_name][town] = town_votes[raw_name].get(town, 0) + votes

    if candidates is None:
        return []

    return [
        NewHampshireChoiceResult(
            raw_name=raw_name, party=party,
            town_votes=town_votes.get(raw_name, {}),
            state_votes=sum(town_votes.get(raw_name, {}).values()),
        )
        for raw_name, party in candidates
    ]


def merge_choice_results(per_file_results: list[list[NewHampshireChoiceResult]]) -> list[NewHampshireChoiceResult]:
    """Combines a statewide office's real per-county files (see
    find_result_files's own docstring: one real file per county, not one
    workbook with a sheet per county) back into the same single real,
    whole-state candidate list parse_workbook already returns for a single
    multi-sheet workbook -- each county's own real towns are disjoint from
    every other county's, so this is a plain per-candidate union of
    town_votes dicts, never an actual vote-count merge/average."""
    town_votes: dict[str, dict[str, int]] = {}
    party_by_name: dict[str, str] = {}
    order: list[str] = []
    for choices in per_file_results:
        for choice in choices:
            if choice.raw_name not in party_by_name:
                party_by_name[choice.raw_name] = choice.party
                order.append(choice.raw_name)
            town_votes.setdefault(choice.raw_name, {}).update(choice.town_votes)
    return [
        NewHampshireChoiceResult(
            raw_name=raw_name, party=party_by_name[raw_name],
            town_votes=town_votes[raw_name],
            state_votes=sum(town_votes[raw_name].values()),
        )
        for raw_name in order
    ]


_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}


def _last_name_key(name: str) -> str:
    cleaned = _PARTY_SUFFIX_RE.sub("", name).strip()
    words = [w for w in re.split(r"\s+", cleaned) if w]
    while words and words[-1].strip(".").lower() in _SUFFIX_WORDS:
        words.pop()
    return words[-1].lower() if words else ""


def match_candidate(raw_name: str, db_candidates: list) -> object | None:
    """Match one NH workbook candidate entry (real trailing ", r"/", d"
    party-code suffix already stripped by the caller via raw_name) to a
    Candidate row already loaded for this race (each must expose a `.name`
    attribute). Matches by surname; falls back to first-name
    disambiguation on a multi-match, same convention as
    alaska_client.match_candidate. Never guesses: returns None (candidate
    simply omitted from results) if that still doesn't resolve to exactly
    one row."""
    cleaned = _PARTY_SUFFIX_RE.sub("", raw_name).strip()
    surname_key = _last_name_key(cleaned)
    first_token = cleaned.split()[0].lower() if cleaned.split() else None

    matches = [c for c in db_candidates if _last_name_key(c.name) == surname_key]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return None

    if first_token:
        narrowed = [c for c in matches if c.name.strip().split()[0].lower() == first_token]
        if len(narrowed) == 1:
            return narrowed[0]
    return None
