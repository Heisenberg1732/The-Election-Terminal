import io
from types import SimpleNamespace

import openpyxl

from app.models.election import OfficeType
from app.services.new_hampshire_client import (
    find_result_files,
    is_supported_office,
    match_candidate,
    normalize_town_name,
    parse_workbook,
    results_page_url,
)


def _candidate(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


def _make_workbook_bytes(rows: list[list], sheet_name: str | None = None) -> bytes:
    """Builds a real single-sheet .xlsx in memory matching NH's confirmed
    real per-town sheet shape (row 0-1 = title lines, row 2 = candidate
    header, real town/ward rows, then a TOTALS row) -- the same real shape
    a House district's own single sheet uses directly, or one statewide
    office's own per-county sheet."""
    wb = openpyxl.Workbook()
    ws = wb.active
    if sheet_name is not None:
        ws.title = sheet_name
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_multi_sheet_workbook_bytes(sheets: dict[str, list[list]]) -> bytes:
    """Builds a real multi-sheet .xlsx -- a statewide office's own real
    shape (a "Sum {Office}"/"summary {office}" county-subtotal sheet plus
    one real per-county sheet with per-town rows)."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(title=name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- is_supported_office / results_page_url ----------

def test_is_supported_office_covers_real_tracked_offices():
    assert is_supported_office(OfficeType.SENATE)
    assert is_supported_office(OfficeType.HOUSE)
    assert is_supported_office(OfficeType.GOVERNOR)
    assert not is_supported_office(OfficeType.SECRETARY_OF_STATE)


def test_results_page_url_matches_real_confirmed_convention():
    assert results_page_url(2024, "REP") == "https://www.sos.nh.gov/2024-republican-state-primary"
    assert results_page_url(2026, "DEM") == "https://www.sos.nh.gov/2026-democratic-state-primary"


# ---------- find_result_files ----------

# Real page shape confirmed live 2026-08-20 against sos.nh.gov/2024-republican-state-primary.
REAL_SHAPE_HTML = """
<html><body>
<div class="container no-padding">
<div class="field__item"><div>
<p>Governor - <a href="/sites/g/files/x/2024-sp-governor-republican_2.xlsx" filename="a.xlsx">excel</a></p>
<p>Representative in Congress District No. 1 -&nbsp;<a href="/sites/g/files/x/cd1.xlsx" filename="b.xlsx">excel</a>
Representative in Congress District No. 2 -&nbsp;<a href="/sites/g/files/x/cd2.xlsx" filename="c.xlsx">excel</a></p>
<p>State Senate -&nbsp;<a href="/sites/g/files/x/state-senate.xlsx" filename="d.xlsx">excel</a></p>
<p>Executive Council -&nbsp;<a href="/sites/g/files/x/council.xlsx" filename="e.xlsx">excel</a></p>
</div></div>
</body></html>
"""


def test_find_result_files_matches_governor():
    files = find_result_files(REAL_SHAPE_HTML)
    gov = next(f for f in files if f.office_type == OfficeType.GOVERNOR)
    assert gov.district is None
    assert gov.url == "https://www.sos.nh.gov/sites/g/files/x/2024-sp-governor-republican_2.xlsx"


def test_find_result_files_splits_two_links_in_one_paragraph():
    # Real regression this guards (confirmed live 2026-08-20): NH's own
    # page puts District 1 and District 2's label+link pairs back to back
    # inside ONE <p>, not two separate paragraphs.
    files = find_result_files(REAL_SHAPE_HTML)
    house_files = [f for f in files if f.office_type == OfficeType.HOUSE]
    assert {f.district for f in house_files} == {"1", "2"}
    d1 = next(f for f in house_files if f.district == "1")
    assert d1.url.endswith("cd1.xlsx")
    d2 = next(f for f in house_files if f.district == "2")
    assert d2.url.endswith("cd2.xlsx")


def test_find_result_files_skips_untracked_state_legislature_offices():
    files = find_result_files(REAL_SHAPE_HTML)
    assert all(f.office_type != OfficeType.OTHER_STATEWIDE for f in files)
    assert len(files) == 3  # Governor + 2 House districts -- State Senate/Executive Council excluded


# ---------- parse_workbook ----------

# A House district's own real shape: one single sheet, real per-town rows
# directly (no county layer at all -- a congressional district doesn't
# align to whole counties).
REAL_DISTRICT_SHAPE_ROWS = [
    ["", "State of New Hampshire - Primary Election"],
    ["2024-09-10", "Representative in Congress - District No. 1 - Republican"],
    ["", "Kelly Ayotte, r", "Chuck Morse, r", "Joyce Craig, d", "Write-Ins", "Overvotes", "Undervotes"],
    ["Belknap", 5869, 2528, 20, 15, 8, 123],
    ["Carroll", 4181, 2292, 13, 6, 2, 67],
    ["TOTALS", 10050, 4820, 33, 21, 10, 190],
    [None, None, None, None, None, None, None],
]


def test_parse_workbook_extracts_real_town_and_state_totals():
    content = _make_workbook_bytes(REAL_DISTRICT_SHAPE_ROWS)
    choices = parse_workbook(content)
    ayotte = next(c for c in choices if c.raw_name == "Kelly Ayotte, r")
    assert ayotte.party == "REP"
    assert ayotte.town_votes == {"Belknap": 5869, "Carroll": 4181}
    assert ayotte.state_votes == 10050


def test_parse_workbook_reads_party_from_candidates_own_suffix():
    # NH's semi-closed primary lets a Democratic candidate appear as a
    # real write-in on the Republican ballot -- must never be assumed
    # REP just because it's on this sheet.
    content = _make_workbook_bytes(REAL_DISTRICT_SHAPE_ROWS)
    choices = parse_workbook(content)
    craig = next(c for c in choices if c.raw_name == "Joyce Craig, d")
    assert craig.party == "DEM"


def test_parse_workbook_excludes_write_ins_overvotes_undervotes_columns():
    content = _make_workbook_bytes(REAL_DISTRICT_SHAPE_ROWS)
    choices = parse_workbook(content)
    assert {c.raw_name for c in choices} == {"Kelly Ayotte, r", "Chuck Morse, r", "Joyce Craig, d"}


def test_parse_workbook_ignores_trailing_blank_row_after_totals():
    content = _make_workbook_bytes(REAL_DISTRICT_SHAPE_ROWS)
    choices = parse_workbook(content)
    assert "" not in choices[0].town_votes
    assert len(choices[0].town_votes) == 2


def test_parse_workbook_returns_empty_for_unrecognized_shape():
    content = _make_workbook_bytes([["nothing", "here"], ["at", "all"]])
    assert parse_workbook(content) == []


def test_parse_workbook_re_derives_state_total_rather_than_trusting_totals_row():
    # The sheet's own "TOTALS" row (10050) is deliberately wrong here --
    # parse_workbook must sum the real town rows itself (5869+4181=10050
    # would coincidentally match, so use a row set where a trusted-totals
    # bug would visibly diverge).
    rows = [
        ["", "State of New Hampshire - Primary Election"],
        ["2024-09-10", "Governor - Republican"],
        ["", "Kelly Ayotte, r"],
        ["Belknap", 100],
        ["Carroll", 50],
        ["TOTALS", 999999],  # a real source inconsistency this module must not trust blindly
    ]
    content = _make_workbook_bytes(rows)
    choices = parse_workbook(content)
    assert choices[0].state_votes == 150


def test_parse_workbook_skips_summary_sheet_variants():
    # Real, confirmed live: the primary's own summary sheet is named "Sum
    # Gov" (a separate word), the general election's own is "summary gov"
    # (one word, no word boundary after "sum") -- both must be skipped, not
    # read as if they were a per-town sheet (which would inject bare county
    # names as phantom "towns").
    sheets = {
        "Sum Gov": [
            ["", "State of New Hampshire - Primary Election"],
            ["2024-09-10", "Governor - Republican"],
            ["Summary By Counties", "Kelly Ayotte, r"],
            ["Belknap", 5869],
            ["TOTALS", 5869],
        ],
        "Belknap Gov": [
            ["", "State of New Hampshire - Primary Election"],
            ["2024-09-10", "Governor - Republican"],
            ["Belknap County", "Kelly Ayotte, r"],
            ["Alton", 661],
            ["Barnstead", 364],
            ["TOTALS", 1025],
        ],
    }
    content = _make_multi_sheet_workbook_bytes(sheets)
    choices = parse_workbook(content)
    ayotte = next(c for c in choices if c.raw_name == "Kelly Ayotte, r")
    assert ayotte.town_votes == {"Alton": 661, "Barnstead": 364}
    assert "Belknap" not in ayotte.town_votes


def test_parse_workbook_aggregates_ward_rows_to_the_real_city():
    # Both real separator variants confirmed live: "Concord Ward 1" (a
    # statewide office's own per-county sheet) and "Manchester - Ward 1"
    # (a House district's own single sheet).
    rows = [
        ["", "State of New Hampshire - Primary Election"],
        ["2024-09-10", "Governor - Republican"],
        ["", "Kelly Ayotte, r"],
        ["Concord Ward 1", 100],
        ["Concord Ward 2", 200],
        ["Manchester - Ward 1", 50],
        ["Manchester - Ward 2", 75],
        ["Bow", 30],
        ["TOTALS", 455],
    ]
    content = _make_workbook_bytes(rows)
    choices = parse_workbook(content)
    ayotte = choices[0]
    assert ayotte.town_votes == {"Concord": 300, "Manchester": 125, "Bow": 30}


# ---------- normalize_town_name ----------

def test_normalize_town_name_passes_through_ordinary_towns():
    assert normalize_town_name("Alton") == "Alton"


def test_normalize_town_name_rolls_up_wards_to_the_city():
    assert normalize_town_name("Laconia Ward 3") == "Laconia"
    assert normalize_town_name("Dover - Ward 4") == "Dover"


def test_normalize_town_name_resolves_north_country_aliases():
    # Real, hand-confirmed exceptions (see _TOWN_NAME_ALIASES) -- Census's
    # own County.name for these either drops the grant/purchase/location
    # word entirely or spells/punctuates it differently than the
    # workbook's own real label.
    assert normalize_town_name("Chandler's Purchase") == "Chandlers"
    assert normalize_town_name("Second College Grant") == "Second College"
    assert normalize_town_name("Bean's Grant") == "Beans Grant"
    assert normalize_town_name("Wentworth's Location") == "Wentworth Location"
    assert normalize_town_name("Wentworth") == "Wentworth Town"


# ---------- match_candidate ----------

def test_match_candidate_strips_real_party_suffix():
    candidates = [_candidate("Kelly Ayotte")]
    assert match_candidate("Kelly Ayotte, r", candidates) is candidates[0]


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    candidates = [_candidate("Jon Kiper"), _candidate("Joyce Craig")]
    assert match_candidate("Jon Kiper, d", candidates) is candidates[0]


def test_match_candidate_returns_none_for_no_surname_match():
    candidates = [_candidate("Kelly Ayotte")]
    assert match_candidate("Someone Else, r", candidates) is None
