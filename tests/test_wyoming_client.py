import httpx
import pytest

from app.models.election import OfficeType
from app.services import wyoming_client
from app.services.wyoming_client import (
    find_statewide_summary_pdf_url,
    is_supported_office,
    surname_sort_key,
)


# ---------- find_statewide_summary_pdf_url ----------

RESULTS_PAGE_HTML = """
<html><body>
<a href="/Elections/Docs/2026/2026_WY_Primary_Election_Candidates.pdf">Candidate Roster</a>
<a href="/Elections/Docs/2026/Results/Primary/2026_Statewide_Candidates_Summary.pdf">Statewide Candidates Summary</a>
<a href="/Elections/2026ElectionInformation.aspx">Election Info</a>
</body></html>
"""


def test_find_statewide_summary_pdf_url_matches_real_link():
    url = find_statewide_summary_pdf_url(RESULTS_PAGE_HTML)
    assert url == "https://sos.wyo.gov/Elections/Docs/2026/Results/Primary/2026_Statewide_Candidates_Summary.pdf"


def test_find_statewide_summary_pdf_url_ignores_unrelated_pdf():
    html = '<a href="/Elections/Docs/2026/2026_WY_Primary_Election_Candidates.pdf">Candidate Roster</a>'
    assert find_statewide_summary_pdf_url(html) is None


def test_find_statewide_summary_pdf_url_none_when_nothing_posted_yet():
    html = "<html><body><a href='/Elections/ElectionResults.aspx'>Results</a></body></html>"
    assert find_statewide_summary_pdf_url(html) is None


# ---------- is_supported_office ----------

def test_is_supported_office_covers_real_2026_wy_statewide_races():
    assert is_supported_office(OfficeType.SENATE)
    assert is_supported_office(OfficeType.HOUSE)
    assert is_supported_office(OfficeType.GOVERNOR)
    assert not is_supported_office(OfficeType.ATTORNEY_GENERAL)


# ---------- _parse_page (real primary-night PDF shape, verified live 2026-08-18) ----------

REAL_SENATE_REP_PAGE_TEXT = """Statewide Candidates Unofficial Summary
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
Big Horn
Platte 47 2,089 32 396 64 8 2 66
Washakie 37 1,472 34 395 67 4 0 42
Weston
Total 84 3,561 66 791 131 12 2 108
Last Updated:
8/18/26 21:29:05 MDT
Page 1 of 12
"""

REAL_SENATE_DEM_CONTINUED_PAGE_TEXT = """Statewide Candidates Unofficial Summary
Wyoming Primary Election - August 18, 2026
UNOFFICIAL RESULTS
United States Senator, Continued
Counties Reporting:
2 of 23
Democratic
Billy James
Write-Ins Overvotes Undervotes
Benavidez Byrd
Albany
Platte 42 128 3 0 7
Washakie 30 88 1 0 5
Total 72 216 4 0 12
Last Updated:
8/18/26 21:29:05 MDT
Page 2 of 12
"""

REAL_OFFICIAL_SENATE_PAGE_TEXT = REAL_SENATE_REP_PAGE_TEXT.replace(
    "Statewide Candidates Unofficial Summary", "Statewide Candidates Official Summary"
).replace("UNOFFICIAL RESULTS\n", "")

UNTRACKED_CONTEST_PAGE_TEXT = """Statewide Candidates Unofficial Summary
Wyoming Primary Election - August 18, 2026
UNOFFICIAL RESULTS
State Auditor
Counties Reporting:
2 of 23
Republican
Kristi
Write-Ins Overvotes Undervotes
Racines
Total 3,927 15 0 470
"""

AMBIGUOUS_OVERFLOW_PAGE_TEXT = """Statewide Candidates Unofficial Summary
Wyoming Primary Election - August 18, 2026
UNOFFICIAL RESULTS
United States Representative, Continued
Counties Reporting:
2 of 23
Republican Democratic
Elena Lisa
Write-Ins Overvotes Undervotes Write-Ins Overvotes Undervotes
Del Real Kinney
Total 12 100 198 66 215 3 0 20
"""


def test_parse_page_reads_real_total_row_in_ballot_order():
    result = wyoming_client._parse_page(REAL_SENATE_REP_PAGE_TEXT)
    assert result is not None
    assert result.office_type == OfficeType.SENATE
    assert result.party == "REP"
    # Trailing 12, 2, 108 are Write-Ins/Overvotes/Undervotes -- excluded.
    assert result.votes_in_ballot_order == [84, 3561, 66, 791, 131]


def test_parse_page_reads_real_counties_reporting_fraction():
    result = wyoming_client._parse_page(REAL_SENATE_REP_PAGE_TEXT)
    assert result.pct_reporting == pytest.approx(2 / 23)


def test_parse_page_handles_continued_page_title():
    result = wyoming_client._parse_page(REAL_SENATE_DEM_CONTINUED_PAGE_TEXT)
    assert result is not None
    assert result.office_type == OfficeType.SENATE
    assert result.party == "DEM"
    assert result.votes_in_ballot_order == [72, 216]


def test_parse_page_none_for_untracked_contest():
    assert wyoming_client._parse_page(UNTRACKED_CONTEST_PAGE_TEXT) is None


def test_parse_page_none_for_ambiguous_multi_party_overflow_page():
    # Real edge case (US House overflow, verified live) -- two party
    # headings on one page means the Total row can't be safely split
    # between them, so this must refuse rather than guess.
    assert wyoming_client._parse_page(AMBIGUOUS_OVERFLOW_PAGE_TEXT) is None


# ---------- is_official_page / parse_statewide_summary_pdf certification signal ----------

def test_is_official_page_detects_real_document_wording():
    assert wyoming_client._is_official_page("Statewide Candidates Official Summary") is True
    assert wyoming_client._is_official_page("Statewide Candidates Unofficial Summary") is False
    assert wyoming_client._is_official_page("no signal here") is None


# ---------- surname_sort_key ----------

def test_surname_sort_key_takes_last_token():
    assert surname_sort_key("Harriet Hageman") == "hageman"


def test_surname_sort_key_strips_generational_suffix():
    assert surname_sort_key("Sergio A. Maldonado, Sr.") == "maldonado"


def test_surname_sort_key_orders_a_real_candidate_list_alphabetically():
    names = ["Sam Mead", "Harriet Hageman", "Jimmy Skovgard", "John Holtz", "Jill M. Edwards"]
    assert sorted(names, key=surname_sort_key) == [
        "Jill M. Edwards", "Harriet Hageman", "John Holtz", "Sam Mead", "Jimmy Skovgard",
    ]


# ---------- HTTP fetches, via a mocked transport ----------

@pytest.mark.asyncio
async def test_fetch_results_page_html_sends_user_agent():
    seen_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers["user-agent"] = request.headers.get("user-agent")
        return httpx.Response(200, text=RESULTS_PAGE_HTML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        html = await wyoming_client.fetch_results_page_html(client, "https://sos.wyo.gov/x.aspx")
    assert html == RESULTS_PAGE_HTML
    assert seen_headers["user-agent"] == wyoming_client.USER_AGENT


# ---------- county_pbp_pdf_url / fetch_county_pbp_pdf ----------

def test_county_pbp_pdf_url_matches_real_verified_pattern():
    # Confirmed live 2026-08-19 against real 2024 files for both a
    # single-word and a multi-word county name.
    assert wyoming_client.county_pbp_pdf_url(2024, "Natrona", "PRIMARY") == (
        "https://sos.wyo.gov/Elections/Docs/2024/Results/Primary/2024_Natrona_County_Primary_PbP.pdf"
    )
    assert wyoming_client.county_pbp_pdf_url(2024, "Big Horn", "GENERAL") == (
        "https://sos.wyo.gov/Elections/Docs/2024/Results/General/2024_Big_Horn_County_General_PbP.pdf"
    )


@pytest.mark.asyncio
async def test_fetch_county_pbp_pdf_returns_none_on_real_404_not_posted_yet():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="not found")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await wyoming_client.fetch_county_pbp_pdf(client, 2026, "Natrona", "PRIMARY")
    assert result is None


@pytest.mark.asyncio
async def test_fetch_county_pbp_pdf_returns_bytes_when_posted():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"%PDF-fake-bytes")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await wyoming_client.fetch_county_pbp_pdf(client, 2026, "Natrona", "PRIMARY")
    assert result == b"%PDF-fake-bytes"


# ---------- _parse_county_page (real per-county PbP page shape, verified
# live 2026-08-19 against the real 2024 Natrona County primary PDF) ----------

REAL_COUNTY_SENATE_REP_PAGE_TEXT = """Natrona County Official Precinct-by-Precinct Summary
Wyoming Primary Election - August 20, 2024
United States Senator
Republican
John John Reid
Write-Ins Overvotes Undervotes
Precinct Barrasso Holtz Rasner
7-1 49 2 22 0 0 0
7-2 45 2 15 0 0 2
Total 8,713 899 3,275 229 5 392
Page 2 of 32
"""

REAL_COUNTY_SENATE_DEM_CONTINUED_PAGE_TEXT = """Natrona County Official Precinct-by-Precinct Summary
Wyoming Primary Election - August 20, 2024
United States Senator, Continued
Democratic
Scott D
Write-Ins Overvotes Undervotes
Precinct Morrow
7-1 2 0 0 1
7-2 1 0 0 0
Total 937 16 1 91
Page 4 of 32
"""

REAL_COUNTY_CONTINUATION_PAGE_NO_TOTAL_TEXT = """Natrona County Official Precinct-by-Precinct Summary
Wyoming Primary Election - August 20, 2024
United States Senator
Republican
John John Reid
Write-Ins Overvotes Undervotes
Precinct Barrasso Holtz Rasner
1-1 78 14 46 5 0 0
1-2 85 16 29 3 0 5
Precincts Continue
on Next Page
Page 1 of 32
"""


def test_parse_county_page_reads_real_total_row_in_ballot_order():
    result = wyoming_client._parse_county_page(REAL_COUNTY_SENATE_REP_PAGE_TEXT)
    assert result is not None
    assert result.office_type == OfficeType.SENATE
    assert result.party == "REP"
    assert result.votes_in_ballot_order == [8713, 899, 3275]


def test_parse_county_page_is_final_when_document_says_official():
    result = wyoming_client._parse_county_page(REAL_COUNTY_SENATE_REP_PAGE_TEXT)
    assert result.is_final is True


def test_parse_county_page_handles_continued_page_title():
    result = wyoming_client._parse_county_page(REAL_COUNTY_SENATE_DEM_CONTINUED_PAGE_TEXT)
    assert result is not None
    assert result.office_type == OfficeType.SENATE
    assert result.party == "DEM"
    assert result.votes_in_ballot_order == [937]


def test_parse_county_page_none_for_mid_block_continuation_page():
    # Real "Precincts Continue on Next Page" page -- no Total row yet, so
    # this must yield nothing rather than guess a partial total.
    assert wyoming_client._parse_county_page(REAL_COUNTY_CONTINUATION_PAGE_NO_TOTAL_TEXT) is None


def test_parse_county_page_none_for_untracked_contest():
    text = REAL_COUNTY_SENATE_REP_PAGE_TEXT.replace("United States Senator", "House District 35")
    assert wyoming_client._parse_county_page(text) is None
