"""Protect actual count reconciliation, municipality identity and election matching."""

from datetime import date
from types import SimpleNamespace as NS

import openpyxl
import pytest

from app.models.election import OfficeType
from ingestion import michigan_municipal as mi


def workbook(tmp_path, *, double=False, bad_mode=False, bad_footer=False):
    path = tmp_path / "returns.xlsx"
    w = openpyxl.Workbook()
    s = w.active
    s.append(["Page: 6 of 34", None, None, None, None, None, "2026-11-06"])
    s.append(["United States Senator (Vote for  1)"])
    s.append([])
    s.append(["Precinct", "Times Cast", "Registered Voters", None, "Precinct", "Alex Alpha\n(DEM)", "Blair Beta\n(REP)", "Write-in", "Total Votes"])
    for label in ["City of Example, Precinct 1", "City of Example, CB 1"]:
        s.append([label])
        s.append(["Early Voting", 20, 100, None, "Early Voting", 12, 7, 1, 20])
        s.append(["Election Day", 30, 100, None, "Election Day", 18, 11, 1, 30])
        s.append(["Absentee", 50, 100, None, "Absentee", 30, 19, 1, 50])
        s.append(["Total", 100, 100, None, "Total", 60, 37 if not bad_mode else 36, 3, 100 if not bad_mode else 99])
        if double:
            s.append(["Total", 100, 100, None, "Total", 60, 37, 3, 100])
    s.append(["Wayne County - Total", 200, 100, None, "Wayne County - Total", 120, 74, 6, 200])
    s.append(["County - Total", 200, 100, None, "County - Total", 120 if not bad_footer else 119, 74, 6, 200 if not bad_footer else 199])
    w.save(path)
    return path


def race(office=OfficeType.SENATE, **kwargs):
    return NS(
        id=1,
        office=NS(type=office, district=None),
        election_type=NS(value="GENERAL"),
        election_date=date(2026, 11, 3),
        party=None,
        candidates=[NS(id=1, name="Alex Alpha", party="DEM", withdrawn=False), NS(id=2, name="Blair Beta", party="REP", withdrawn=False)],
        **kwargs,
    )


SOURCE = {"kind": "GENERAL", "election_date": "2026-11-03", "source_name": "Official county", "source_url": "https://example.test/results"}


def test_workbook_counts_totals_once_including_counting_boards(tmp_path):
    contests = list(mi.workbook_contests(workbook(tmp_path)))
    assert len(contests) == 1
    assert contests[0]["totals"] == [120, 74, 6]
    assert len(contests[0]["precincts"]) == 2


@pytest.mark.parametrize("error", ["double", "bad_mode", "bad_footer"])
def test_duplicate_totals_and_failed_mode_or_footer_reconciliation_are_rejected(tmp_path, error):
    with pytest.raises(ValueError):
        list(mi.workbook_contests(workbook(tmp_path, **{error: True})))


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        # The five statewide boards and courts: their own office, never the Governor.
        ("Governor of Wayne State University", (OfficeType.OTHER_STATEWIDE, "wayne state university")),
        ("State Board of Education (Vote for 2)", (OfficeType.OTHER_STATEWIDE, "state board education")),
        ("Trustee of Michigan State University (Vote for  2)", (OfficeType.OTHER_STATEWIDE, "michigan state university")),
        ("University of Michigan Regent", (OfficeType.OTHER_STATEWIDE, "university michigan")),
        ("Justice of Supreme Court - 8 Year Term", (OfficeType.OTHER_STATEWIDE, "supreme court")),
        # Local boards stay out.
        ("Community College Board of Trustees Member (Vote for 2)", None),
        ("Grand Rapids Board of Education (Vote for 3)", None),
        ("Township Trustee for Midland Township (Vote for 4)", None),
        ("Board of Trustees Member Lake Michigan College", None),
        ("City Proposal 1", None),
        ("United States Senator", (OfficeType.SENATE, None)),
        ("Governor and Lieutenant Governor", (OfficeType.GOVERNOR, None)),
        ("Representative in Congress 6th District - Dem", (OfficeType.HOUSE, "6")),
        ("State Senator District 14", (OfficeType.STATE_LEG_UPPER, "14")),
        ("State Proposal 26-2", (OfficeType.BALLOT_MEASURE, "2")),
        ("Proposal 2026-1 Constitutional Convention", (OfficeType.BALLOT_MEASURE, "1")),
        ("State Proposal 2026-2", (OfficeType.BALLOT_MEASURE, "2")),
        ("Representative in State Legislature 55th District", (OfficeType.STATE_LEG_LOWER, "55")),
        ("City of Clawson Property Disposition Proposal 26-1", None),
    ],
)
def test_scope_does_not_confuse_university_governors_or_local_ballot_questions(title, expected):
    assert mi.office_scope(title) == expected


def test_exact_mapping_keeps_same_named_city_and_township_separate(monkeypatch):
    def init(self, state, county):
        self.items = [{"geoid": "city", "full": "example city", "bare": "example", "types": {"city"}}, {"geoid": "town", "full": "example township", "bare": "example", "types": {"township"}}]

    monkeypatch.setattr(mi.Municipalities, "__init__", init)
    index = mi.ExactMunicipalities("26", "26125")
    assert index.assign("City of Example, Precinct 1") == "city"
    assert index.assign("Example Township, Precinct 1") == "town"
    assert index.assign("Example, Precinct 1") is None
    assert index.assign("Exampl City, Precinct 1") is None
    reviewed = mi.ExactMunicipalities("26", "26125", {"example": {"geoid": "city", "source_url": "https://example.test/official-ballot"}})
    assert reviewed.assign("Example, Precinct 1") == "city"
    with pytest.raises(ValueError):
        mi.ExactMunicipalities("26", "26125", {"example": {"geoid": "another-county", "source_url": "https://example.test/"}})


def test_candidate_party_spelling_middle_initial_and_governor_tickets():
    r = race(OfficeType.GOVERNOR)
    r.candidates[0].party = "Democratic"
    assert mi.candidate_match(r, {"name": "DEM Alex Q. Alpha/Someone Else", "party": "DEM"}).id == 1
    assert mi.candidate_match(r, {"name": "Alex Alpha and Someone Else", "party": "DEM"}).id == 1
    assert mi.candidate_match(r, {"name": "DEM Alex Alpha & Someone Else", "party": "DEM"}).id == 1
    r.candidates.append(NS(id=3, name="Alex R. Alpha", party="DEM", withdrawn=False))
    assert mi.candidate_match(r, {"name": "Alex T. Alpha", "party": "DEM"}) is None


def test_race_date_and_stage_are_required_and_unknown_choices_stay_in_denominator(tmp_path):
    contest = list(mi.workbook_contests(workbook(tmp_path)))[0]
    r = race()
    index = NS(assign=lambda _: "2616300001")
    rows, report = mi.normalized_rows([r], SOURCE, [contest], index)
    assert [v["votes"] for v in rows] == [120, 74]
    assert {v["total_votes"] for v in rows} == {200}  # includes six actual write-ins
    assert all(v["is_final"] == "false" for v in rows)
    assert report[0]["unmapped_choices"] == ["Write-in"]
    assert not mi.normalized_rows([r], dict(SOURCE, election_date="2024-11-05"), [contest], index)[0]
    assert not mi.normalized_rows([r], dict(SOURCE, kind="PRIMARY"), [contest], index)[0]


def test_unassigned_precinct_or_unknown_leading_candidate_cannot_shade_wrong_winner(tmp_path):
    contest = list(mi.workbook_contests(workbook(tmp_path)))[0]
    assert not mi.normalized_rows([race()], SOURCE, [contest], NS(assign=lambda _: None))[0]
    contest["precincts"] = [("City of Example, Precinct 1", [10, 5, 100])]
    assert not mi.normalized_rows([race()], SOURCE, [contest], NS(assign=lambda _: "x"))[0]


def test_duplicate_source_contests_are_not_summed_into_one_race(tmp_path):
    contest = list(mi.workbook_contests(workbook(tmp_path)))[0]
    with pytest.raises(ValueError, match="duplicate source contests"):
        mi.normalized_rows([race()], SOURCE, [contest, contest], NS(assign=lambda _: "x"))


def enhanced_payload():
    return {
        "ballotItemWithBreakdown": {
            "name": [{"languageId": "en", "text": "United States Senator"}],
            "summaryResults": {
                "ballotOptions": [
                    {"id": "a", "name": [{"languageId": "en", "text": "Alex Alpha"}], "party": {"abbreviation": "DEM"}, "voteCount": 60},
                    {"id": "b", "name": [{"languageId": "en", "text": "Blair Beta"}], "party": {"abbreviation": "REP"}, "voteCount": 40},
                ]
            },
            "voteTotal": 100,
            "reportingStatus": {"totalUnits": 1, "reportingUnits": 1},
            "breakdownResultCount": 1,
            "breakdownResults": [
                {
                    "precinct": {"id": "precinct1", "name": [{"languageId": "en", "text": "Example Township, Precinct 1"}]},
                    "voteTotal": 100,
                    "ballotOptions": [{"id": "b", "voteCount": 40, "groupResults": [{"voteCount": 20}, {"voteCount": 20}]}, {"id": "a", "voteCount": 60}],
                }
            ],
        }
    }


def test_enhanced_precinct_options_match_by_id_and_not_order():
    result = mi.enhanced_contest(enhanced_payload())
    assert result["totals"] == [60, 40]
    assert result["precincts"] == [("Example Township, Precinct 1", [60, 40])]
    assert result["progress"] == 1.0


@pytest.mark.parametrize("problem", ["truncated", "duplicate", "wrong_candidate", "wrong_count", "wrong_modes"])
def test_enhanced_rejects_incomplete_or_non_reconciling_results(problem):
    payload = enhanced_payload()
    d = payload["ballotItemWithBreakdown"]
    if problem == "truncated":
        d["breakdownResultCount"] = 2
    elif problem == "duplicate":
        d["breakdownResults"] *= 2
        d["breakdownResultCount"] = 2
    elif problem == "wrong_candidate":
        d["breakdownResults"][0]["ballotOptions"][0]["id"] = "stranger"
    elif problem == "wrong_count":
        d["summaryResults"]["ballotOptions"][0]["voteCount"] = 61
    else:
        d["breakdownResults"][0]["ballotOptions"][0]["groupResults"][0]["voteCount"] = 21
    with pytest.raises(ValueError):
        mi.enhanced_contest(payload)
