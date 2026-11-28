"""Tests for the BC election-night and Alberta referendum results scrapers.

The BC fixture is a trimmed real extract of the archived 2024 Elections BC ENR
page; the Alberta fixture is a trimmed real extract of the 2021 referendum
results page. The 2026 pages do not exist yet (see each client's docstring),
so the ED-layout and landing-page cases below are written by hand.
"""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services import alberta_referendum_results_client as ab
from app.services import alberta_referendum_updater, bc_enr_client, bc_live_updater
from ingestion import build_alberta_referendum_results as ab_build
from ingestion import build_bc_live_results as bc_build

FIXTURES = Path(__file__).parent / "fixtures"
BASELINE = json.loads(
    (Path(__file__).parent.parent / "app" / "static" / "data" / "bc_election_results.json").read_text(encoding="utf-8")
)


def _bc_page():
    return bc_enr_client.parse_candidate_page((FIXTURES / "bc_enr_candidate_2024_sample.html").read_text(encoding="utf-8"))


# ---------------- BC


def test_bc_page_header_and_ridings():
    page = _bc_page()
    assert page.as_of == "October 21, 2024 16:00 PST"
    assert page.pct_boxes_reporting == 100.0
    assert page.turnout_pct == 57.43
    assert page.initial_count == "Complete" and page.final_count == "October 26, 2024"
    assert [r.name for r in page.ridings] == ["Abbotsford-Mission", "Abbotsford South", "Abbotsford West"]
    first = page.ridings[0]
    assert first.total_valid_votes == 23814
    assert first.advance_boxes == (5, 5) and first.final_day_boxes == (16, 16)
    assert [(c.name, c.party, c.votes) for c in first.candidates] == [
        ("Pam Alexis", "BC NDP", 10560),
        ("Reann Gasper", "Conservative Party", 13254),
    ]


def test_bc_2026_election_night_page_layout_is_read():
    """The real 2026 election-night page (trimmed extract, Oct 24 2026 22:07 PST) has five cells per candidate row instead of 2024's six; it used to parse to zero ridings."""
    page = bc_enr_client.parse_candidate_page((FIXTURES / "bc_enr_candidate_2026_sample.html").read_text(encoding="utf-8"))
    assert page.as_of.startswith("October 24, 2026 22:07 PST")
    assert [r.name for r in page.ridings] == ["Abbotsford-Mission", "Abbotsford South"]
    first = page.ridings[0]
    assert first.total_valid_votes == 20629 and first.advance_boxes == (5, 5) and first.final_day_boxes == (75, 75)
    assert [(c.name, c.party, c.votes) for c in first.candidates] == [
        ("Pam Alexis", "BC NDP", 7429), ("Virender Dass", "OneBC", 525), ("Lakhwinder Jhaj", "CentreBC", 726), ("Darryl Kropp", "Conservative Party", 11655), ("Jeff Monds", "Libertarian", 294),
    ]                                                                              # the Total / Rejected / Considered rows are not candidates
    assert first.candidates[3].vote_pct == 56.38


def test_bc_unaffiliated_candidates_are_independent():
    assert bc_enr_client.normalize_party("IND") == "Independent"
    assert bc_enr_client.normalize_party("") == "Independent"
    assert bc_enr_client.normalize_party("BC NDP") == "BC NDP"


def test_bc_page_without_a_results_table_parses_to_no_ridings():
    assert bc_enr_client.parse_candidate_page("<html><body><p>Results will be posted here</p></body></html>").ridings == []


def test_bc_build_results_leads_but_does_not_call_before_final():
    data = bc_build.build_results(_bc_page(), "https://example/enr.html", BASELINE)
    assert data["live"] is True and data["isFinal"] is False  # final count not complete
    assert data["electionDate"] == "2026-10-24"
    ridings = data["ridings"]
    assert len(ridings) == 3
    code = next(c for c, r in BASELINE["ridings"].items() if r["name"] == "Abbotsford-Mission")
    assert ridings[code]["leadingParty"] == "Conservative Party"
    assert not any(c["elected"] for c in ridings[code]["candidates"])  # no call until final
    assert ridings[code]["pctReporting"] == 100.0
    assert data["seats"] == {"Conservative Party": 3}
    assert data["seatsWithChange"]["Conservative Party"]["seatChange"] == 3 - BASELINE["seats"]["Conservative Party"]


def test_bc_final_count_marks_the_winner_elected():
    page = _bc_page()
    page.final_count = "Complete"
    data = bc_build.build_results(page, "u", BASELINE)
    assert data["isFinal"] is True
    code = next(c for c, r in BASELINE["ridings"].items() if r["name"] == "Abbotsford South")
    assert [c["elected"] for c in data["ridings"][code]["candidates"]] == [True, False, False]


def test_bc_discovery_finds_the_candidate_link(monkeypatch):
    monkeypatch.delenv("BC_ENR_CANDIDATE_URL", raising=False)

    class Resp:
        text = '<a href="https://electionsbcenr.blob.core.windows.net/electionsbcenr/Results_8123_GE-2026-10-24_Candidate.html">By candidate</a>'

        def raise_for_status(self):
            pass

    class Session:
        def get(self, *a, **k):
            return Resp()

    assert bc_enr_client.discover_candidate_url(Session()).endswith("Results_8123_GE-2026-10-24_Candidate.html")


def test_bc_discovery_returns_none_when_no_link(monkeypatch):
    monkeypatch.delenv("BC_ENR_CANDIDATE_URL", raising=False)

    class Resp:
        text = "<html>nothing yet</html>"

        def raise_for_status(self):
            pass

    class Session:
        def get(self, *a, **k):
            return Resp()

    assert bc_enr_client.discover_candidate_url(Session()) is None


def test_bc_refresh_cadence_tightens_on_election_night():
    tz = ZoneInfo("America/Vancouver")
    assert bc_live_updater.refresh_interval(datetime(2026, 10, 15, 12, tzinfo=tz)).total_seconds() == 3600
    assert bc_live_updater.refresh_interval(datetime(2026, 10, 24, 20, tzinfo=tz)).total_seconds() == 60
    assert bc_live_updater.refresh_interval(datetime(2026, 10, 30, 12, tzinfo=tz)).total_seconds() == 600


# ---------------- Alberta


def test_alberta_parses_the_real_2021_referendum_layout():
    result = ab.parse_question_page((FIXTURES / "alberta_referendum_2021_sample.html").read_text(encoding="utf-8"))
    assert (result.yes, result.no) == (642501, 399169)
    assert [(d.name, d.yes, d.no) for d in result.divisions] == [("ACME", 106, 29), ("AIRDRIE", 8161, 3438), ("ALBERTA BEACH", 192, 60)]
    assert result.is_official is False  # the page does not say "official"


def test_alberta_parses_an_electoral_division_layout_by_header_text():
    html = """<table><tr><th>ED</th><th>ED Name</th><th>Valid</th><th>Yes</th><th>No</th></tr>
      <tr class="showTotal"><td colspan="2">Total</td><td>30</td><td>20<br>66.7%</td><td>10<br>33.3%</td></tr>
      <tr><td>2</td><td>AIRDRIE-COCHRANE</td><td>10</td><td>6</td><td>4</td></tr>
      <tr><td>3</td><td>BANFF-KANANASKIS</td><td>20</td><td>14</td><td>6</td></tr></table>
      <p>Unofficial results</p>"""
    result = ab.parse_question_page(html)
    assert (result.yes, result.no) == (20, 10)
    assert [(d.number, d.name, d.yes, d.no) for d in result.divisions] == [
        ("2", "AIRDRIE-COCHRANE", 6, 4),
        ("3", "BANFF-KANANASKIS", 14, 6),
    ]
    assert result.is_official is False


def test_alberta_landing_page_without_a_yes_no_table_is_none():
    assert ab.parse_question_page("<html><table><tr><th>ED</th><th>LIB</th><th>NDP</th></tr></table></html>") is None


def test_alberta_question_url_pattern():
    assert ab.question_url(1).endswith("orEDResultsReferendum2026.cfm?EventId=202601")
    assert ab.question_url(10).endswith("orEDResultsReferendum2026.cfm?EventId=202610")


def test_alberta_apply_results_keeps_wording_and_sets_status():
    data = {"status": "UPCOMING", "questions": [{"number": 1, "text": "Q1", "results": None}, {"number": 2, "text": "Q2", "results": None}]}
    result = ab.QuestionResult(yes=5, no=3, divisions=[ab.Division("AIRDRIE-COCHRANE", "2", 3, 1)], is_official=False)
    ab_build.apply_results(data, {1: result, 2: None})
    assert data["questions"][0]["text"] == "Q1"
    assert data["questions"][0]["results"]["yesVotes"] == 5
    assert data["questions"][0]["results"]["divisions"]["airdriecochrane"] == {"name": "AIRDRIE-COCHRANE", "yes": 3, "no": 1, "pollsReporting": None, "totalPolls": None}
    assert data["questions"][1]["results"] is None
    assert data["status"] == "COUNTING"


def test_alberta_refresh_cadence():
    tz = ZoneInfo("America/Edmonton")
    assert alberta_referendum_updater.refresh_interval(datetime(2026, 10, 19, 21, tzinfo=tz)).total_seconds() == 60
    assert alberta_referendum_updater.refresh_interval(datetime(2026, 10, 25, 12, tzinfo=tz)).total_seconds() == 600
    assert alberta_referendum_updater.refresh_interval(datetime(2026, 10, 10, 12, tzinfo=tz)).total_seconds() == 3600


def test_alberta_unofficial_feed_parsing():
    html = """<script>options = {
        countyMun: '8400',
        version: '3.3.0',
        questions: [{"questionID":1,"questionNumber":1,"questionText":"a"},{"questionID":11,"questionNumber":10,"questionText":"b"}],
        wards: [{"ward":"01","wardName":"01 - Calgary-Acadia"},{"ward":"02","wardName":"02 - Calgary-Beddington"}],
        wardCount: 2
    };</script>"""
    version, ids, names = ab.parse_unofficial_page(html)
    assert version == "3.3.0" and ids == {1: 1, 10: 11} and names["01"] == "Calgary-Acadia"
    payload = {"referendumResults": {"votes": {"questionStats": [
        {"questionID": 11, "yesVotes": 900, "noVotes": 100, "wardStats": [{"ward": "01", "yesVotes": 60, "noVotes": 40}, {"ward": "02", "yesVotes": None, "noVotes": None}]},
    ]}}}
    result = ab.parse_unofficial_question(payload, 11, names)
    assert (result.yes, result.no, result.is_official) == (900, 100, False)
    # an unreported division is kept with 0 votes (the map needs every division); its voting-area counts say it has reported nothing
    assert [(d.name, d.yes, d.no) for d in result.divisions] == [("Calgary-Acadia", 60, 40), ("Calgary-Beddington", 0, 0)]
    assert ab.parse_unofficial_question(payload, 5, names) is None


def test_alberta_unofficial_results_marked_counting_with_choice_labels():
    data = {"status": "UPCOMING", "note": "", "questions": [{"number": 10, "category": "INDEPENDENCE", "results": None}]}
    summary = ab.UnofficialSummary(100, 4000, 5586, "2026-10-20T14:00:00+00:00")
    ab_build.apply_unofficial(data, {10: ab.QuestionResult(yes=9, no=1, divisions=[], is_official=False)}, summary)
    assert data["status"] == "COUNTING" and data["pollsReporting"] == 4000 and data["totalPolls"] == 5586
    assert data["questions"][0]["results"]["options"]["yes"] == "Remain in Canada" and data["questions"][0]["results"]["official"] is False
    assert ab_build.normalize_division("Calgary-Bhullar-McCall") == "calgarymccall"


def test_alberta_unofficial_divisions_carry_voting_area_counts():
    names = {"01": "Calgary-Acadia", "02": "Calgary-Beddington"}
    payload = {"referendumResults": {
        "wards": [{"ward": "01", "pollsReporting": 3, "totalPolls": 57}, {"ward": "02", "pollsReporting": 0, "totalPolls": 40}],
        "votes": {"questionStats": [{"questionID": 1, "yesVotes": 10, "noVotes": 5, "wardStats": [
            {"ward": "01", "yesVotes": 10, "noVotes": 5}, {"ward": "02", "yesVotes": None, "noVotes": None}]}]}}}
    result = ab.parse_unofficial_question(payload, 1, names)
    by_name = {d.name: d for d in result.divisions}
    assert (by_name["Calgary-Acadia"].polls_reporting, by_name["Calgary-Acadia"].total_polls) == (3, 57)
    assert (by_name["Calgary-Beddington"].yes, by_name["Calgary-Beddington"].polls_reporting) == (0, 0)       # nothing counted yet
    out = ab_build.result_json(result)
    assert out["pollsReporting"] == 3 and out["totalPolls"] == 97
    assert out["divisions"]["calgaryacadia"]["totalPolls"] == 57


def test_alberta_map_controls_are_wired():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "app/static/js/map_app.js").read_text(encoding="utf-8")
    css = (root / "app/static/css/style.css").read_text(encoding="utf-8")
    assert "renderAlbertaTreeMap" in js and "albertaDivisionOutstandingShare" in js and "syncAlbertaMultiselectFeatures" in js
    assert "alberta-referendum-selected" in css and 'alberta-referendum-selected #color-mode-toggle [data-mode="VOTES_LEFT"]' in css
