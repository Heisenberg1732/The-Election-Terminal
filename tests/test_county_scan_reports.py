"""Scanned county reports: a precinct counts only when its figures prove themselves; the column-block spreadsheet checks each row."""
import pytest

from ingestion import county_precinct_reports as reports
from ingestion import county_scan_reports as scan


def page(*lines):
    """Recognised words for lines of text, one line every 40 pixels."""
    words = []
    for row, line in enumerate(lines):
        for column, token in enumerate(line.split()):
            words.append({"t": token, "x": 20 + column * 90, "y": 40 * row, "w": 80, "h": 20})
    return words


def stark(precinct, first, second, total):
    return page("PREC REPORT-GROUP DETAIL", "NOVEMBER 3, 2026", "STARK COUNTY, IL", f"0001 {precinct}", "U.S. SENATOR", "(VOTE FOR) 1",
                f"Juliana Stratton (DEM) . {first}", f"Don Tracy (REP) {second}", f"Total . {total}")


def test_a_precinct_needs_a_reading_that_adds_up():
    readings = {"28": [stark("Elmira", "32", "", "136")], "35": [stark("Elmira", "32", "104", "136")]}   # "104" lost at one size
    contest, = scan.parse("scan-detail", readings, "Stark")
    assert contest["title"] == "U.S. Senator" and contest["totals"] == [104, 32] and contest["withheld"] == []
    readings = {"28": [stark("Elmira", "32", "104", "136"), stark("Penn", "5", "", "50")]}
    readings["28"][1] = stark("Penn", "5", "", "50")
    contest, = scan.parse("scan-detail", readings, "Stark")
    assert contest["withheld"] == ["Penn"] and [p for p, _ in contest["precincts"]] == ["Elmira"]


def test_two_readings_that_both_add_up_but_disagree_withhold_the_precinct():
    readings = {"28": [stark("Elmira", "32", "104", "136"), stark("Penn", "10", "40", "50")],
                "35": [stark("Elmira", "32", "104", "136"), stark("Penn", "40", "10", "50")]}
    contest, = scan.parse("scan-detail", readings, "Stark")
    assert contest["withheld"] == ["Penn"]


def test_percentages_stand_in_where_no_total_is_printed():
    assert scan.adds_up("scan-percent", [("A", 108, "8372"), ("B", 21, "1628")], None)
    assert not scan.adds_up("scan-percent", [("A", 108, "8372"), ("B", 0, "")], None)        # B's figures were lost
    assert not scan.adds_up("scan-percent", [("A", 8, "8372"), ("B", 21, "1628")], None)


def test_write_in_remainder_is_allowed_only_when_every_row_proves_itself():
    assert scan.adds_up("scan-summary", [("A", 203, True), ("B", 270, True)], 474)
    assert not scan.adds_up("scan-summary", [("A", 203, True), ("B", 270, False)], 474)
    assert not scan.adds_up("scan-summary", [("A", 203, True), ("B", 270, True)], 520)


@pytest.mark.parametrize("title, expected", [
    ("47TH STATE SENATOR D47", "State Senator 47th District"), ("93RD REP.IN THE G.A. D93", "State Representative 93rd District"),
    ("CONGRESSIONAL 12TH DISTRICT REPRESENTATIVE", "Representative in Congress 12th District"), ("GOV .AND LT.GOV.", "Governor"),
    ("COUNTY TREASURER", None), ("STATE ATTORNEY", None),
])
def test_only_state_and_federal_titles_are_read(title, expected):
    assert scan.office(title) == expected


def test_column_blocks_check_every_row():
    sheet = [("Forest County, Pennsylvania",), ("2026 General Election Results",), ("Governor and Lieutenant Governor",),
             (None, "Barnett", "Green", "Totals"), ("Josh Shapiro, Austin Davis (D) ", 49, 57, 106), ("SCATTERED", 0, 0, 0), (None,)]
    contest, = reports.parse_column_blocks([sheet], "Forest")
    assert contest["choices"][0] == {"name": "Josh Shapiro", "party": "DEM", "write_in": False}
    assert contest["precincts"] == [("Barnett", [49, 0]), ("Green", [57, 0])]
    sheet[4] = ("Josh Shapiro, Austin Davis (D) ", 49, 57, 107)
    with pytest.raises(ValueError):
        reports.parse_column_blocks([sheet], "Forest")
