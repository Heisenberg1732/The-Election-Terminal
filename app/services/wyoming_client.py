"""Client for Wyoming's official election-night results (sos.wyo.gov).

Real, important caveat this whole module is built around (confirmed live
2026-08-18 by fetching the actual 2026 primary results page): Wyoming has
NO live per-race API/JSON/XML feed of any kind, unlike Florida/Alaska/
California. Its Secretary of State posts a single statewide "unofficial"
summary PDF once results start coming in on election night -- genuinely
real-time in that it's the same-night unofficial count, but there is no
true per-county breakdown available AT ALL until days-to-weeks later, once
county canvassing boards certify. A later, SEPARATE certified county-level
ingestion step (not this module, which is scoped to election-night results
only) is the honest way to eventually add Wyoming county detail -- this
module never fabricates one.

Reverse-engineered against sos.wyo.gov's real, confirmed page/file
conventions:
  - The results page for a given cycle (e.g.
    https://sos.wyo.gov/Elections/Docs/2026/2026PrimaryResults.aspx) links
    to whatever statewide summary PDF(s) have been posted so far -- there is
    no fixed, guessable filename to hit directly, so this module discovers
    the real current link from the page itself rather than guessing a URL.
  - That PDF is TEXT (not scanned/image). Confirmed live 2026-08-18 against
    the REAL primary-night file (2026_Statewide_Candidates_Summary.pdf,
    "UNOFFICIAL RESULTS", 12 pages) -- genuinely different in shape from a
    later CERTIFIED general-election file: one page (or two, for a contest
    whose parties don't both fit on one page -- the second is titled
    "<Contest>, Continued") per contest, each page shaped like:
        Statewide Candidates Unofficial Summary
        Wyoming Primary Election - August 18, 2026
        UNOFFICIAL RESULTS
        United States Senator
        Counties Reporting:
        2 of 23
        Republican
        Jill M Harriet John Sam Jimmy
        Write-Ins Overvotes Undervotes
        Edwards Hageman Holtz Mead Skovgard
        Albany
        ...
        Platte 47 2,089 32 396 64 8 2 66
        ...
        Total 84 3,561 66 791 131 12 2 108
    Two real things this format gives directly, more reliable than trying
    to infer them: a real "Counties Reporting: N of 23" line (used as
    pct_reporting straight from the source, replacing the county-row
    dash-counting this module used against the 2024 general-election
    format, which has no such line), and a real "Total" row -- the
    statewide sum, which is all this module needs (see class docstring:
    no real per-county breakdown exists at all yet).
  - No "(PARTY)" suffix on candidate names here (unlike a later certified
    general-election file) -- candidates are grouped under a plain
    "Republican"/"Democratic" heading instead, and their names wrap across
    a first-names row and a separate surnames row with no reliable 1:1
    token alignment (a compound first/middle name like "Jill M" spans two
    tokens for one candidate). Rather than reconstruct exact names from
    that wrapping, this reads only the Total row's real vote-count columns
    in their real left-to-right order, and matches them positionally
    against this app's own real candidate roster for that office+party
    SORTED ALPHABETICALLY BY SURNAME -- confirmed live: every contest
    checked (Senate, Governor, Secretary of State, US House) lists
    candidates in strict alphabetical-by-surname order within each party,
    Wyoming's own standard ballot convention. If this app's own real active
    (non-withdrawn) candidate count for that race doesn't exactly match the
    PDF's real column count, this never guesses which column belongs to
    whom -- see WyomingResultsProvider, which is where this positional
    match actually happens (it needs race.candidates, so it can't live in
    this DB-free module).
  - A withdrawn-but-still-printed candidate (Wyoming's own real disclosure,
    e.g. "* Frank Chapman withdrew his candidacy after official ballots had
    been printed... still appear here") adds an extra real column this
    module has no way to distinguish from an active candidate column --
    exactly the kind of case the strict count-match above is there to
    refuse rather than guess at.
  - Wyoming's 2026 federal races are U.S. Senate and the state's single
    at-large U.S. House seat. 2026 is ALSO a real Wyoming gubernatorial
    year (4-year term, last elected 2022) -- this app tracks a real WY
    Governor primary today too.

Real per-county source (confirmed live 2026-08-19): sos.wyo.gov also
publishes one "Official Precinct-by-Precinct Summary" PDF PER COUNTY, at a
fully predictable URL --
  https://sos.wyo.gov/Elections/Docs/{year}/Results/{Primary|General}/
    {year}_{County_With_Underscores}_County_{Primary|General}_PbP.pdf
(multi-word counties join with underscores, e.g. "Big Horn" ->
"Big_Horn" -- confirmed live against 2024's Big_Horn and Hot_Springs
files). Unlike the statewide summary PDF above, this filename pattern is
fully predictable, so this module constructs it directly rather than
discovering a link from a results-index page; a real 404 (confirmed live
for every 2026 county immediately post-primary, matching 2024's real
precedent of these appearing only once each county's canvassing board
certifies -- days to weeks after election night) means "not posted yet",
never treated as an error or a reason to fabricate a placeholder.

This per-county PDF has a REAL, machine-readable text layer (confirmed via
pdfplumber against 2024 Natrona/Teton files -- NOT a scanned image, no OCR
needed). Its page shape mirrors the statewide file closely -- same
"<Contest>[, Continued]" title-per-party-block convention, same bare
"Republican"/"Democratic" heading, same real "Total" row at the end of
each party's block -- but adds real per-precinct rows in between (this
app's own schema only ever models state- or county-level results, never
precinct, so those rows are real detail this module reads past rather
than a source of any ambiguity) and a multi-page "Precincts Continue on
Next Page" marker instead of a "Counties Reporting" line. The document's
own title literally says "Official" (never "Unofficial") on every 2024
sample checked -- consistent with these files only being posted after
county certification, so a per-county Total row is treated as this
county's real final tally (is_final=True) once _is_official_page confirms
it, same certification-detection convention as the statewide file.

Pure functions only -- no ResultsProvider/DB dependency, matching every
other *_client.py in this app. See app/services/results_provider.py's
WyomingResultsProvider for the adapter (statewide is unconditional; the
per-county layer above is additive and simply contributes nothing for a
county whose file isn't posted yet).
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import httpx
import pdfplumber
from bs4 import BeautifulSoup

from app.models.election import OfficeType

BASE_URL = "https://sos.wyo.gov"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

_CONTEST_NAME_TO_OFFICE: dict[str, OfficeType] = {
    "United States Senator": OfficeType.SENATE,
    "United States Representative": OfficeType.HOUSE,
    # Wyoming has no Lieutenant Governor office at all (confirmed: this
    # app's own WY Governor candidates are stored individually, never as a
    # combined ticket) -- verified live 2026-08-18 against the real primary
    # PDF: the contest's real title is exactly "Governor", no qualifier.
    "Governor": OfficeType.GOVERNOR,
}

_COUNTIES_REPORTING_RE = re.compile(r"Counties Reporting:\s*\n?\s*(\d+)\s*of\s*(\d+)", re.IGNORECASE)
_NUMBER_RE = re.compile(r"-|[\d,]+")
_PARTY_LINE_TO_CODE = {"Republican": "REP", "Democratic": "DEM"}

# Wyoming's real, fixed 23 counties (unchanging administrative boundaries,
# not election data -- same tolerance CLAUDE.md already extends to other
# structural facts like _OFFICE_KEYWORDS). Printed by the statewide summary
# PDF in this exact alphabetical order, one real row per county, ahead of
# the "Total" row -- see _parse_county_rows.
WY_COUNTY_NAMES: tuple[str, ...] = (
    "Albany", "Big Horn", "Campbell", "Carbon", "Converse", "Crook", "Fremont",
    "Goshen", "Hot Springs", "Johnson", "Laramie", "Lincoln", "Natrona", "Niobrara",
    "Park", "Platte", "Sheridan", "Sublette", "Sweetwater", "Teton", "Uinta",
    "Washakie", "Weston",
)


@dataclass(frozen=True)
class WyomingPartyTotals:
    office_type: OfficeType
    party: str  # "REP" or "DEM"
    # Real statewide vote totals in the PDF's own real left-to-right column
    # order (see module docstring: Wyoming's own standard is alphabetical
    # by surname within each party) -- matched to actual named candidates
    # by WyomingResultsProvider, which has access to this app's real
    # candidate roster for the race.
    votes_in_ballot_order: list[int]
    pct_reporting: float
    # Real per-county rows for this same office+party, in the same
    # left-to-right ballot order as votes_in_ballot_order, keyed by this
    # app's own real County.name spelling (see WY_COUNTY_NAMES) -- see
    # _parse_county_rows. A county absent here (rather than present with
    # zeros) means the PDF's own text didn't yet carry a row for it.
    county_votes_in_ballot_order: dict[str, list[int]] = field(default_factory=dict)


@dataclass(frozen=True)
class WyomingResults:
    party_totals: list[WyomingPartyTotals]
    is_official: bool  # see _is_official_page


def is_supported_office(office_type: OfficeType) -> bool:
    return office_type in _CONTEST_NAME_TO_OFFICE.values()


def find_statewide_summary_pdf_url(html: str) -> str | None:
    """The real, currently-linked statewide summary PDF for this results
    page -- discovered from the page's own links (there's no fixed,
    guessable filename across years/cycles, see module docstring), matching
    a link whose href or text mentions both "statewide" and
    "candidate"/"summary". None if nothing has been posted yet (the real,
    disclosed election-night gap this module is built to expect, never a
    guessed placeholder URL)."""
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if not href.lower().endswith(".pdf"):
            continue
        haystack = f"{href} {a.get_text(' ', strip=True)}".lower()
        if "statewide" in haystack and ("candidate" in haystack or "summary" in haystack):
            return href if href.startswith("http") else f"{BASE_URL}{href if href.startswith('/') else '/' + href}"
    return None


async def fetch_results_page_html(client: httpx.AsyncClient, page_url: str) -> str:
    resp = await client.get(page_url, headers=HEADERS)
    resp.raise_for_status()
    return resp.text


async def fetch_pdf_bytes(client: httpx.AsyncClient, pdf_url: str) -> bytes:
    resp = await client.get(pdf_url, headers=HEADERS)
    resp.raise_for_status()
    return resp.content


def county_pbp_pdf_url(year: int, county_name: str, election_type: str) -> str:
    """This county's real, predictable per-county Precinct-by-Precinct
    summary PDF URL (see module docstring) -- existence is only ever
    confirmed by actually fetching it (see fetch_county_pbp_pdf), never
    assumed from this URL alone."""
    slug = county_name.strip().replace(" ", "_")
    kind = "Primary" if election_type.upper() == "PRIMARY" else "General"
    return f"{BASE_URL}/Elections/Docs/{year}/Results/{kind}/{year}_{slug}_County_{kind}_PbP.pdf"


async def fetch_county_pbp_pdf(
    client: httpx.AsyncClient, year: int, county_name: str, election_type: str
) -> bytes | None:
    """None when this county's real per-county file hasn't been posted yet
    (a real 404 -- see module docstring: these only appear once county
    canvassing certifies, days-to-weeks after election night -- never an
    error and never a reason to guess/fabricate one)."""
    url = county_pbp_pdf_url(year, county_name, election_type)
    resp = await client.get(url, headers=HEADERS)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.content


def _contest_office_type(lines: list[str]) -> OfficeType | None:
    for ln in lines:
        for name, office_type in _CONTEST_NAME_TO_OFFICE.items():
            if ln == name or ln == f"{name}, Continued":
                return office_type
    return None


def _row_candidate_totals(
    numbers: list[str], has_write_in_trio: bool, has_withdrawn_column: bool
) -> list[int] | None:
    """Shared real-number-suffix logic for any one row's (Total, or a real
    per-county row -- see _parse_county_rows) trailing numeric columns,
    given what this PAGE's own header already proved is really present.

    See _parse_party_total_line for why has_write_in_trio must come from
    the page's header rather than being assumed -- a "Continued" page's
    first section has none, so its Total (and every real county row above
    it) is ALL candidate columns, no trailing WI/OV/UV to strip."""
    if has_write_in_trio and len(numbers) < 3:
        return None
    candidate_numbers = numbers[:-3] if has_write_in_trio else numbers

    # A real candidate who withdrew AFTER ballots were printed still gets
    # its own real, disclosed vote column ("* Withdrawn Candidate", with a
    # footnote naming them -- confirmed live 2026-08-19: Wyoming's House
    # Republican primary names Frank Chapman this way) rather than being
    # removed from the printed ballot. This app has no reliable way to
    # attribute that one column to a specific Candidate row from the page
    # text alone (the module deliberately never reconstructs per-column
    # names from wrapped headers -- see module docstring), so it's simply
    # dropped here, same as the WI/OV/UV trio -- WyomingResultsProvider's
    # own strict active-candidate-count match is what actually verifies
    # the remaining columns line up with this app's real, non-withdrawn
    # roster for the contest, so a wrong assumption about this column's
    # position would surface as a refused match, never a silent
    # misattribution.
    if has_withdrawn_column:
        candidate_numbers = candidate_numbers[:-1]

    candidate_totals = [int(n.replace(",", "")) if n != "-" else 0 for n in candidate_numbers]
    return candidate_totals or None


def _parse_party_total_line(lines: list[str]) -> tuple[OfficeType, str, list[int]] | None:
    """The (office, party, real vote totals in ballot order) a page's own
    "Total" row gives, shared by both the statewide summary page shape and
    the per-county PbP page shape (see module docstring -- both use the
    same "<Contest>[, Continued]" / bare party heading / Total-row
    convention). None if this page isn't a single, unambiguous (office,
    party) section this app tracks -- including a page carrying more than
    one party heading (a rare real overflow case) rather than guess how to
    split its Total row between them."""
    office_type = _contest_office_type(lines)
    if office_type is None:
        return None  # an untracked contest (President, state legislature, ballot measures, ...)

    party_lines = [ln for ln in lines if ln in _PARTY_LINE_TO_CODE]
    if len(party_lines) != 1:
        return None
    party = _PARTY_LINE_TO_CODE[party_lines[0]]

    total_line = next((ln for ln in lines if ln == "Total" or ln.startswith("Total ")), None)
    if total_line is None:
        return None
    numbers = _NUMBER_RE.findall(total_line[len("Total"):].strip())

    # A contest whose real candidate field is large enough to need its own
    # "Continued" page (confirmed live 2026-08-19: Wyoming's real House
    # Republican primary, 9 named candidates + a withdrawn-candidate
    # column) doesn't repeat the "Write-Ins Overvotes Undervotes" header
    # on THIS page at all -- that trio is pushed entirely onto the
    # Continued page instead (interleaved there with the next contest's
    # own columns, which is why that page is correctly refused elsewhere
    # for carrying more than one party heading). Stripping a trailing
    # trio that was never actually printed here would silently drop the
    # LAST THREE REAL CANDIDATES' vote totals -- confirmed live: doing so
    # cut Wyoming's real Chuck Gray/Reid Rasner/withdrawn-Chapman columns
    # (31,222 / 10,807 / 2,161 real votes) off entirely. Only drop the
    # trailing 3 when this page's own header proves they're really here.
    has_write_in_trio = "Write-Ins Overvotes Undervotes" in lines
    has_withdrawn_column = any("Withdrawn" in ln for ln in lines)
    candidate_totals = _row_candidate_totals(numbers, has_write_in_trio, has_withdrawn_column)
    if candidate_totals is None:
        return None

    return office_type, party, candidate_totals


def _parse_county_rows(lines: list[str]) -> list[tuple[str, list[int]]]:
    """Real per-county rows on ONE statewide-summary page, in the same
    left-to-right candidate order as that page's own Total row.

    Confirmed live 2026-08-20: contrary to this module's original
    assumption (see module docstring history), Wyoming's real 2026
    statewide summary PDF prints a full real per-county breakdown --
    one row per county, immediately on election night -- not just the
    final statewide aggregate. This is now this app's PRIMARY Wyoming
    per-county source: the separate per-county Precinct-by-Precinct PDFs
    (see _parse_county_page below) use a broken/obfuscated embedded font
    with no real ToUnicode mapping on the large majority of counties
    (confirmed live: 17 of 23, ~74%, render as unreadable glyph codes via
    both pdfplumber and PyMuPDF) and aren't posted until weeks after
    certification regardless -- this breakdown has neither problem, since
    it's the exact same real, clean text layer the Total row already
    parses from."""
    office_type = _contest_office_type(lines)
    if office_type is None:
        return []
    party_lines = [ln for ln in lines if ln in _PARTY_LINE_TO_CODE]
    if len(party_lines) != 1:
        return []
    has_write_in_trio = "Write-Ins Overvotes Undervotes" in lines
    has_withdrawn_column = any("Withdrawn" in ln for ln in lines)

    rows = []
    for name in WY_COUNTY_NAMES:
        row_line = next((ln for ln in lines if ln == name or ln.startswith(f"{name} ")), None)
        if row_line is None:
            continue
        numbers = _NUMBER_RE.findall(row_line[len(name):].strip())
        totals = _row_candidate_totals(numbers, has_write_in_trio, has_withdrawn_column)
        if totals is not None:
            rows.append((name, totals))
    return rows


def _parse_page(text: str) -> WyomingPartyTotals | None:
    """One statewide-summary page's real party totals -- see
    _parse_party_total_line for the shared parsing this builds on."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    parsed = _parse_party_total_line(lines)
    if parsed is None:
        return None
    office_type, party, candidate_totals = parsed

    m = _COUNTIES_REPORTING_RE.search(text)
    pct_reporting = (int(m.group(1)) / int(m.group(2))) if m and int(m.group(2)) else 0.0
    county_votes = dict(_parse_county_rows(lines))

    return WyomingPartyTotals(
        office_type=office_type, party=party, votes_in_ballot_order=candidate_totals, pct_reporting=pct_reporting,
        county_votes_in_ballot_order=county_votes,
    )


# The document's own real header literally says "Statewide Candidates
# Official Summary" once county canvassing boards have certified, vs. an
# election-night drop's real header saying "Unofficial" instead (both
# confirmed live) -- a real, structural certification signal straight from
# the document text, not inferred from a filename.
def _is_official_page(text: str) -> bool | None:
    lowered = text.lower()
    if "unofficial" in lowered:
        return False
    if "official" in lowered:
        return True
    return None


def parse_statewide_summary_pdf(pdf_bytes: bytes) -> WyomingResults:
    """Every tracked office+party's real statewide vote totals from the
    summary PDF (see module docstring for the real page shape) --
    untracked-contest and ambiguous-overflow pages are silently skipped,
    not an error. is_official is real (see _is_official_page) and defaults
    to False (never assume certified) if the document's own wording is
    ever ambiguous."""
    party_totals: list[WyomingPartyTotals] = []
    official_flags: list[bool] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            official = _is_official_page(text)
            if official is not None:
                official_flags.append(official)
            parsed = _parse_page(text)
            if parsed is not None:
                party_totals.append(parsed)
    is_official = bool(official_flags) and all(official_flags)
    return WyomingResults(party_totals=party_totals, is_official=is_official)


@dataclass(frozen=True)
class WyomingCountyPartyTotals:
    office_type: OfficeType
    party: str  # "REP" or "DEM"
    # This ONE county's real vote totals, in the PDF's own real
    # left-to-right column order -- same positional surname-matching
    # convention as WyomingPartyTotals.votes_in_ballot_order (see module
    # docstring).
    votes_in_ballot_order: list[int]
    # See module docstring: these files are only posted once county
    # canvassing certifies, so a Total row found here is real, final data
    # for this county -- confirmed via the doc's own "Official" wording,
    # never assumed just because the file exists.
    is_final: bool


def _parse_county_page(text: str) -> WyomingCountyPartyTotals | None:
    """One per-county PDF page's real party totals for that one county --
    see _parse_party_total_line for the shared parsing this builds on. A
    page with no Total row (a mid-block "Precincts Continue on Next Page"
    continuation) correctly yields None here, same as an untracked
    contest."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    parsed = _parse_party_total_line(lines)
    if parsed is None:
        return None
    office_type, party, candidate_totals = parsed
    return WyomingCountyPartyTotals(
        office_type=office_type,
        party=party,
        votes_in_ballot_order=candidate_totals,
        is_final=bool(_is_official_page(text)),
    )


def parse_county_pbp_pdf(pdf_bytes: bytes) -> list[WyomingCountyPartyTotals]:
    """Every tracked office+party's real vote totals for THIS ONE COUNTY,
    read from its own precinct-by-precinct summary PDF (see module
    docstring). Real per-precinct rows and untracked-contest pages are
    silently skipped, not an error -- this app's schema has no
    precinct-level granularity to put them in, and the party's own Total
    row already gives the real county-wide number this module needs."""
    results: list[WyomingCountyPartyTotals] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            parsed = _parse_county_page(text)
            if parsed is not None:
                results.append(parsed)
    return results


_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}


def surname_sort_key(name: str) -> str:
    """Best-effort real surname, used to sort this app's own candidate
    roster into the same order Wyoming's real ballot uses (alphabetical by
    surname within each party -- see module docstring) so
    WyomingResultsProvider can match the PDF's real, unnamed vote-count
    columns positionally. Strips a trailing generational suffix first (same
    convention as every other *_client.py's own surname key)."""
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    while words and words[-1].strip(".,").lower() in _SUFFIX_WORDS:
        words.pop()
    return words[-1].strip(",").lower() if words else ""
