"""County precinct reports and the New York City certified files, on made-up fixtures."""
import csv
import io
import json

import pytest

from ingestion import county_precinct_reports as reports
from ingestion import municipal_expansion as expansion

HEAD = """Summary Results Report OFFICIAL RESULTS
General Election
November 3, 2026 NORTHAMPTON COUNTY,
{precinct}
"""

PAGE = HEAD.format(precinct="010001-1 ALLEN TWSP NORTH") + """STATISTICS
Ballots Cast - Total 12 8 4 0
GOVERNOR AND LIEUTENANT GOVERNOR
Vote For 1
DEM SHAPIRO / DAVIS 7 4 3 0
REP GARRITY / RICHEY 4 3 1 0
Write-In Totals 1 1 0 0
Not Assigned 1 1 0 0
REPRESENTATIVE IN CONGRESS DISTRICT 7
Vote For 1
DEM BOB BROOKS 6 3 3 0
REP RYAN MACKENZIE 5 4 1 0
Write-In Totals 0 0 0 0
Precinct Summary - 11/23/2026 08:44AM Page 1 of 1
"""


def test_the_next_contest_title_is_not_a_candidate():
    governor, congress = reports.parse_electionware([PAGE], "Northampton")
    assert [c["name"] for c in governor["choices"]] == ["SHAPIRO / DAVIS", "GARRITY / RICHEY", "Write-in"]
    assert governor["totals"] == [7, 4, 1]
    assert congress["title"] == "REPRESENTATIVE IN CONGRESS DISTRICT 7"
    assert congress["totals"] == [6, 5, 0]


def test_voting_methods_must_add_up():
    with pytest.raises(ValueError, match="do not add up"):
        reports.parse_electionware([PAGE.replace("7 4 3 0", "7 4 2 0")], "Northampton")


def test_another_election_is_refused():
    with pytest.raises(ValueError, match="heading"):
        reports.parse_electionware([PAGE.replace("General Election", "Primary Election")], "Northampton")


@pytest.mark.parametrize("printed, spelled", [
    ("010001-1 ALLEN TWSP NORTH", "ALLEN Township"),
    ("200001-1 MOORE TWSP BEERSVILLE", "MOORE Township"),
    ("N Annville Twp 2", "North Annville Township"),
    ("SOUTHAMPTON UPPER 2", "SOUTHAMPTON UPPER 2"),
])
def test_report_labels_are_written_the_census_way(printed, spelled):
    assert reports.spelled_out(printed) == spelled


def test_every_configured_county_names_its_evidence():
    rows = json.loads(reports.SOURCES.read_text(encoding="utf-8"))
    assert len({r["county_fips"] for r in rows}) == len(rows)
    for row in rows:
        assert row["url"].startswith("https://") and row["page_url"].startswith("https://")
        patterns = row.get("precinct_patterns", [])
        assert bool(row.get("precincts") or patterns) == bool(row.get("precincts_evidence"))
        assert all(geoid.startswith(row["county_fips"]) for geoid in [*row.get("precincts", {}).values(), *(g for _, g in patterns)])


REPORT = """Precinct Results Report Results
Hamilton County
Official Ballot for the General Election 2026
11/3/2026
Arietta 168 of 284 registered voters = 59.15%
Governor and Lieutenant Governor - (Vote for one)
Choice Party Early Voting Election Day Voting Total
Kathy C. DEM, 8 57.14% 36 24.32% 44 27.16%
Hochul / Adrienne E. WF
Adams
Bruce A. REP, 6 42.86% 112 75.68% 118 72.84%
Blakeman / Todd CON,
Hood VA
Cast Votes: 14 100.00% 148 100.00% 162 100.00%
Undervotes: 0 6 6
"""


def test_results_report_reads_wrapped_names_and_checks_the_total():
    contest, = reports.parse_results_report([REPORT], "Hamilton", wrapped_names=True)
    assert [c["name"] for c in contest["choices"]] == ["Kathy C. Hochul / Adrienne E. Adams", "Bruce A. Blakeman / Todd Hood"]
    assert contest["totals"] == [44, 118]
    plain, = reports.parse_results_report([REPORT], "Hamilton")
    assert [c["name"] for c in plain["choices"]] == ["Kathy C.", "Bruce A."]                       # the second line is then the running mate's
    with pytest.raises(ValueError, match="the report prints"):
        reports.parse_results_report([REPORT.replace("Cast Votes: 14 100.00% 148 100.00% 162", "Cast Votes: 14 100.00% 149 100.00% 163")], "Hamilton")
    with pytest.raises(ValueError, match="total was not found"):
        reports.parse_results_report([REPORT.split("Cast Votes")[0]], "Hamilton")


BUCKS = """Statement of Votes Cast by Geography Page: 1 of 1
Jurisdiction Wide, Gen Elec 11/26 Final, Nov 03, 2026 2026-11-13
2 precincts reported out of 2 total
Choice Votes Vote % ED MI PR
Precinct Bedminster Twp East
GOVERNOR AND LIEUTENANT GOVERNOR (Vote for 1)
Josh Shapiro/Austin Davis 10 62.50% 6 4 0
Stacy Garrity/Jason Richey 6 37.50% 5 1 0
Total 16 100.00% 11 5 0
Precinct Bedminster Twp West
GOVERNOR AND LIEUTENANT GOVERNOR (Vote for 1)
Josh Shapiro/Austin Davis 3 75.00% 2 1 0
Stacy Garrity/Jason Richey 1 25.00% 1 0 0
Total 4 100.00% 3 1 0
All Precincts
GOVERNOR AND LIEUTENANT GOVERNOR (Vote for 1)
Josh Shapiro/Austin Davis 13 65.00% 8 5 0
Total 20 100.00% 14 6 0
"""


def test_statement_by_geography_leaves_the_county_totals_out():
    contest, = reports.parse_geography([BUCKS], "Bucks")
    assert contest["totals"] == [13, 7]
    with pytest.raises(ValueError, match="every precinct reporting"):
        reports.parse_geography([BUCKS.replace("2 precincts reported out of 2", "1 precincts reported out of 2")], "Bucks")


def grid(total_row=(15, 7, 22)):
    def line(x, y, text, sideways=False):
        return (x, y, x + 20, y + 8, sideways, text)

    page = [line(20, 47, "Governor and Lieutenant Governor (Vote for 1)"), line(20, 126, "Precinct"),
            (150, 70, 158, 135, True, "JOSH SHAPIRO"), (160, 70, 168, 135, True, "AND AUSTIN DAVIS (DEM)"),
            (220, 70, 228, 135, True, "STACY GARRITY (REP)"), (290, 70, 298, 135, True, "Total Votes")]
    # A long name wraps onto two lines with the figures beside the first of them.
    for tops, words, values in [((170,), ("Ambler 1",), (10, 4, 14)), ((185, 196), ("Upper Providence Mont", "Clare"), (5, 3, 8)),
                                ((215,), ("Montgomery County - Total",), total_row)]:
        page += [line(20, y, word) for y, word in zip(tops, words)]
        page += [line(x, tops[0], str(v)) for x, v in zip((160, 220, 290), values)]
    return [[line(310, 37, "Statement of Votes Cast"), line(20, 50, "General Election"), line(20, 60, "Montgomery County"), line(20, 70, "November 03, 2026")], page]


def test_a_grid_report_is_checked_against_the_county_total():
    contest, = reports.parse_matrix(grid(), "Montgomery")
    assert [c["name"] for c in contest["choices"]] == ["JOSH SHAPIRO", "STACY GARRITY"]
    assert [l for l, _ in contest["precincts"]] == ["Ambler 1", "Upper Providence Mont Clare"]
    assert contest["totals"] == [15, 7]
    with pytest.raises(ValueError, match="do not add up to the county total"):
        reports.parse_matrix(grid(total_row=(16, 7, 23)), "Montgomery")


def line(unit, tally):
    values = ["1", "2", "Bronx", "IN PLAY", "General Election 2026 - 11/03/2026", "", "Governor", "x", "1", unit, tally]
    out = io.StringIO()
    csv.writer(out).writerow(expansion.NYC_HEADINGS + values)
    return out.getvalue()


def test_new_york_city_ballot_counts_are_not_votes():
    text = line("Public Counter", "90") + line("A Candidate (Democratic)", "1,060") + line("Scattered", "2")
    assert expansion.nyc_ed_totals(text, "Bronx") == {"A Candidate (Democratic)": 1060, "Scattered": 2}
    with pytest.raises(ValueError, match="another election or borough"):
        expansion.nyc_ed_totals(text, "Kings")


def test_new_york_city_certified_total_is_read_from_the_page_that_prints_it():
    def page(*cells):
        out = io.StringIO()
        csv.writer(out).writerow(["Statement and Return for Certification", *cells])
        return out.getvalue()

    text = page("Total for Governor - Bronx County", "Public Counter", "90") + page("Total for Governor - Bronx County", "Total Votes", "254,228")
    assert expansion.nyc_certified_total(text, "Bronx") == 254228
    with pytest.raises(ValueError, match="No single certified total"):
        expansion.nyc_certified_total(text, "Kings")


DETAIL = """Precinct Detail Report
TAZEWELL COUNTY, ILLINOIS
November 3, 2026 General Election
Boynton 1
UNITED STATES SENATOR
Vote For 1
Total Votes 10
Total ED Mail
Juliana Stratton (DEM) 4 3 1
Don Tracy (REP) 5 5 0
Someone Else (WI) 1 1 0
Undervotes 2 1 1
"""


def test_precinct_detail_rows_are_checked_against_the_printed_total():
    contest, = reports.parse_precinct_detail([DETAIL], "Tazewell")
    assert [(c["name"], c["write_in"]) for c in contest["choices"]] == [("Juliana Stratton", False), ("Don Tracy", False), ("Write-in", True)]
    assert contest["totals"] == [4, 5, 1]
    with pytest.raises(ValueError, match="the report prints"):
        reports.parse_precinct_detail([DETAIL.replace("Total Votes 10", "Total Votes 11")], "Tazewell")


def test_a_precinct_name_split_over_two_lines_is_put_back_together():
    page = """Precinct Detail Report
SUSQUEHANNA COUNTY, PA Date: 11/16/2026
GENERAL ELECTION
NOVEMBER 3, 2026
Election Day Results GREAT Page 1/3
BEND BORO
OFFICIAL RESULTS
GOVERNOR AND LT. GOV
Vote For 1
Total Votes 190
Total ED A P
JOSH SHAPIRO / AUSTIN DAVIS 68 45 23 0
(DEM)
STACY GARRITY / JASON 121 111 10 0
RICHEY (REP)
Write-in 1 1 0 0
Undervote 1 1 0 0
"""
    contest, = reports.parse_detail_pages(["CERTIFICATION OF COMPUTATION", page], "Susquehanna")
    assert [label for label, _ in contest["precincts"]] == ["GREAT BEND BORO"]
    assert [c["name"] for c in contest["choices"]] == ["JOSH SHAPIRO", "STACY GARRITY", "Write-in"]
    assert contest["totals"] == [68, 121, 1]


def test_precinct_sheets_must_add_up_to_the_county_total():
    methods = ("Election Day", "Total Votes")
    rows = [("GOVERNOR AND LIEUTENANT GOVERNOR ( 1)",), (None, "JOSH SHAPIRO", None, "Write-in", None, "a named write-in", None),
            ("Precinct", *methods, *methods, *methods), ("ERIE WARD 01 DISTRICT 01", 5, 5, 1, 1, 1, 1),
            ("UNION TWP", 3, 3, 0, 0, 0, 0), ("Total:", 8, 8, 1, 1, 1, 1)]
    contest, = reports.parse_precinct_sheets([rows])
    assert contest["totals"] == [8, 1]                                       # the named write-in is part of "Write-in", not on top of it
    assert reports.spelled_out("ERIE WARD 01 DISTRICT 01") == "ERIE"
    with pytest.raises(ValueError, match="county total"):
        reports.parse_precinct_sheets([rows[:-1] + [("Total:", 9, 9, 1, 1, 1, 1)]])


def clarity(total="12"):
    return f"""<ElectionResult><ElectionName>2026 General Election</ElectionName><ElectionDate>11/3/2026</ElectionDate><Region>Crawford</Region>
<Contest text="GOVERNOR and LIEUTENANT GOVERNOR">
<Choice text="JOSH SHAPIRO and AUSTIN DAVIS" party="DEM" totalVotes="{total}">
<VoteType name="Election Day" votes="12"><Precinct name="ATHENS TWP" votes="12"/><Precinct name="BEAVER TWP" votes="0"/></VoteType></Choice>
<Choice text="SOMEBODY" totalVotes="1"><VoteType name="Election Day" votes="1"><Precinct name="ATHENS TWP" votes="0"/><Precinct name="BEAVER TWP" votes="1"/></VoteType></Choice>
</Contest></ElectionResult>""".encode()


def test_clarity_detail_adds_up_and_reads_names_without_a_party_as_write_ins():
    contest, = reports.parse_clarity_detail(clarity(), "Crawford")
    assert [(c["name"], c["write_in"]) for c in contest["choices"]] == [("JOSH SHAPIRO and AUSTIN DAVIS", False), ("Write-in", True)]
    assert contest["totals"] == [12, 1]
    with pytest.raises(ValueError, match="do not add up to the total"):
        reports.parse_clarity_detail(clarity("13"), "Crawford")
    with pytest.raises(ValueError, match="Unexpected county"):
        reports.parse_clarity_detail(clarity(), "Erie")


@pytest.mark.parametrize("title, district", [("REP IN GEN ASSEM 68TH DISTRICT", "68"), ("REP GEN ASSEMBLY 75TH DISTRICT", "75"),
                                             ("REPRESENTATIVE 81ST DISTRICT", "81"), ("REPRESENTATIVE IN THE GENERAL ASSEMBLY", None)])
def test_shortened_pennsylvania_house_titles(title, district):
    assert reports.pennsylvania_scope(title) == (reports.OfficeType.STATE_LEG_LOWER, district)
