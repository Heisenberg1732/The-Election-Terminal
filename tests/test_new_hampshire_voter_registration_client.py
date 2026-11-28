import io
from datetime import date

import openpyxl

from app.services.new_hampshire_voter_registration_client import (
    _matched_name,
    _parse_link_date,
    find_all_reports,
    find_latest_report,
    parse_workbook,
)


def _make_workbook_bytes(rows: list[list]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Table 1"
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_link_date_basic():
    assert _parse_link_date("August 3, 2026") == date(2026, 8, 3)
    assert _parse_link_date("February 4, 2026") == date(2026, 2, 4)
    assert _parse_link_date("not a date") is None


def test_find_all_reports_and_latest():
    html = """
    <table>
      <tr><td><a href="/files/aug.xlsx">August 3, 2026</a></td></tr>
      <tr><td><a href="/files/may.xlsx">May 4, 2026</a></td></tr>
      <tr><td><a href="/files/feb.xlsx">February 4, 2026</a></td></tr>
      <tr><td><a href="/files/other.pdf">Some Other Link</a></td></tr>
    </table>
    """
    reports = find_all_reports(html)
    assert len(reports) == 3
    latest = find_latest_report(html)
    assert latest.as_of_date == date(2026, 8, 3)
    assert latest.url.endswith("/files/aug.xlsx")
    assert latest.url.startswith("https://www.sos.nh.gov")


def test_find_latest_report_empty_returns_none():
    assert find_latest_report("<html><body>no links here</body></html>") is None


def test_matched_name_direct_match():
    county_names = {"ACWORTH": "Acworth", "ALBANY": "Albany"}
    assert _matched_name("ACWORTH", county_names) == "Acworth"


def test_matched_name_via_alias_table():
    # "Second College Grant" (the workbook's real label, upper-cased here)
    # aliases to this app's real County.name "Second College" -- confirmed
    # live against new_hampshire_client's own hand-verified alias table.
    county_names = {"SECOND COLLEGE": "Second College"}
    assert _matched_name("SECOND COLLEGE GRANT", county_names) == "Second College"


def test_matched_name_unmatched_returns_none():
    county_names = {"ACWORTH": "Acworth"}
    assert _matched_name("NOT A REAL PLACE", county_names) is None


def test_parse_workbook_reads_only_total_rows():
    header = ["Ward/District", "County", "DEM", "REP", "UND", "Total"]
    rows = [
        [None, None, None, None, None, None],
        header,
        ["ACWORTH", None, None, None, None, None],
        [0, "SULLIVAN", 174, 236, 294, 704],
        ["TOTAL ACWORTH", None, 174, 236, 294, 704],
        ["MANCHESTER", None, None, None, None, None],
        [1, "HILLSBOROUGH", 100, 100, 100, 300],
        [2, "HILLSBOROUGH", 100, 100, 100, 300],
        header,  # a real repeated print-page-break header row -- must be skipped, not mistaken for a town
        ["TOTAL MANCHESTER", None, 200, 200, 200, 600],
    ]
    xlsx_bytes = _make_workbook_bytes(rows)
    county_names = {"ACWORTH": "Acworth", "MANCHESTER": "Manchester"}
    result = parse_workbook(xlsx_bytes, county_names)

    assert len(result) == 2
    by_label = {r.raw_label: r for r in result}
    assert by_label["ACWORTH"].dem == 174
    assert by_label["ACWORTH"].rep == 236
    assert by_label["ACWORTH"].other == 294
    assert by_label["ACWORTH"].total == 704
    assert by_label["ACWORTH"].matched_county_name == "Acworth"
    assert by_label["MANCHESTER"].total == 600
    assert by_label["MANCHESTER"].matched_county_name == "Manchester"


def test_parse_workbook_unmatched_town_kept_with_none_match():
    rows = [
        ["TOTAL NOT A REAL TOWN", None, 10, 10, 10, 30],
    ]
    xlsx_bytes = _make_workbook_bytes(rows)
    result = parse_workbook(xlsx_bytes, {"ACWORTH": "Acworth"})
    assert len(result) == 1
    assert result[0].matched_county_name is None
    assert result[0].total == 30
