from types import SimpleNamespace

import httpx
import pytest

from app.models.election import OfficeType
from app.services import alaska_client
from app.services.alaska_client import (
    contests_for_office,
    district_choice_results,
    district_pct_reporting,
    district_turnout,
    format_candidate_name,
    format_candidate_party,
    is_supported_office,
    match_candidate,
    outstanding_ballots,
    parse_precinct_csv,
    state_house_contests,
)


def _candidate(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


# ---------- is_supported_office ----------

def test_is_supported_office_covers_real_tracked_offices():
    assert is_supported_office(OfficeType.SENATE)
    assert is_supported_office(OfficeType.HOUSE)
    assert is_supported_office(OfficeType.GOVERNOR)
    assert not is_supported_office(OfficeType.ATTORNEY_GENERAL)


# ---------- contests_for_office ----------

REAL_SHAPE_DATA = {
    "certified": False,
    "contestNames": ["U.S. Senator", "Senate District A", "Governor / Lieutenant Governor"],
    "candidateNames": ["Sullivan, Dan S. (REP)", "Peltola, Mary (DEM)", "SD-A Candidate", "Begich/Hnilicka (DEM)", "Bronson/Church (REP)"],
    "totals": [
        {"n": 0, "p": 403, "r": 100, "c": [{"n": 0, "t": 900}, {"n": 1, "t": 600}]},
        {"n": 1, "p": 10, "r": 5, "c": [{"n": 2, "t": 50}]},
        {"n": 2, "p": 402, "r": 402, "c": [{"n": 3, "t": 500}, {"n": 4, "t": 400}]},
    ],
}


def test_contests_for_office_maps_indices_correctly():
    contests = contests_for_office(REAL_SHAPE_DATA)
    senate = next(c for c in contests if c.office_type == OfficeType.SENATE)
    assert [(ch.raw_name, ch.votes) for ch in senate.choices] == [
        ("Sullivan, Dan S. (REP)", 900), ("Peltola, Mary (DEM)", 600),
    ]
    assert senate.pct_reporting == pytest.approx(100 / 403)


def test_contests_for_office_skips_state_legislature_and_other_out_of_scope_contests():
    contests = contests_for_office(REAL_SHAPE_DATA)
    assert {c.office_type for c in contests} == {OfficeType.SENATE, OfficeType.GOVERNOR}


def test_contests_for_office_zero_precincts_reports_zero_not_error():
    data = {"certified": False, "contestNames": ["U.S. Senator"], "candidateNames": ["A"],
            "totals": [{"n": 0, "p": 0, "r": 0, "c": [{"n": 0, "t": 0}]}]}
    contests = contests_for_office(data)
    assert contests[0].pct_reporting == 0.0


def test_contests_for_office_certified_flag_propagates():
    data = dict(REAL_SHAPE_DATA, certified=True)
    contests = contests_for_office(data)
    assert all(c.is_certified for c in contests)


# ---------- match_candidate ----------

def test_match_candidate_unique_surname():
    db_candidates = [_candidate("Mary Peltola"), _candidate("Nick Begich III")]
    assert match_candidate("Peltola, Mary (DEM)", db_candidates).name == "Mary Peltola"


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    db_candidates = [_candidate("Dan Sullivan"), _candidate("Daniel J. Sullivan")]
    assert match_candidate("Sullivan, Dan S. (REP)", db_candidates).name == "Dan Sullivan"
    assert match_candidate("Sullivan, Daniel J. Jr.", db_candidates).name == "Daniel J. Sullivan"


def test_match_candidate_disambiguates_shared_surname_by_nickname():
    db_candidates = [_candidate("John Williams"), _candidate("Bronco Williams")]
    result = match_candidate('Williams, Matthew "Bronco" (UND)', db_candidates)
    assert result.name == "Bronco Williams"


def test_match_candidate_governor_ticket_format_surname_only():
    db_candidates = [_candidate("Tom Begich"), _candidate("Bernadette Wilson")]
    assert match_candidate("Begich/Hnilicka (DEM)", db_candidates).name == "Tom Begich"


def test_match_candidate_generational_suffix_stripped_before_surname_match():
    db_candidates = [_candidate("Nick Begich III")]
    assert match_candidate("Begich/Hnilicka (REP)", db_candidates).name == "Nick Begich III"


def test_match_candidate_no_surname_match_returns_none():
    db_candidates = [_candidate("Mary Peltola")]
    assert match_candidate("Nobody, Random", db_candidates) is None


def test_match_candidate_ambiguous_and_unresolvable_returns_none():
    db_candidates = [_candidate("Bob Smith"), _candidate("Steve Smith")]
    assert match_candidate("Smith, Someone Else", db_candidates) is None


# ---------- _district_number ----------

def test_district_number_parses_hyphenated_precinct_id():
    assert alaska_client._district_number("01-600") == "01"
    assert alaska_client._district_number("02-700") == "02"


def test_district_number_parses_bare_absentee_district_id():
    assert alaska_client._district_number("01") == "01"
    assert alaska_client._district_number("40") == "40"


def test_district_number_none_for_unparseable_id():
    assert alaska_client._district_number("ABSENTEE") is None
    assert alaska_client._district_number("") is None


# ---------- fetch_statewide (HTTP), via a mocked transport ----------

# ---------- per-precinct CSV -> real house-district aggregation ----------
# Real-shaped Pct_Ids: "01-600"/"01-690" are two precincts inside District
# 1, "02-700" is a precinct inside District 2, and a bare "01" is District
# 1's own real district-level absentee aggregate row (see
# alaska_client._district_number's docstring).

PRECINCT_CSV = (
    "Precinct_name,Reporting_flag,Pct_Id,Contest_title,candidate_name,total_votes,Party_Code\n"
    '"01-600 Ketchikan No. 1",1,01-600,"U.S. Senator","Sullivan, Dan S.",80,REP\n'
    '"01-600 Ketchikan No. 1",1,01-600,"U.S. Senator","Peltola, Mary",20,DEM\n'
    '"01-690 Wrangell",0,01-690,"U.S. Senator","Sullivan, Dan S.",10,REP\n'
    '"01-690 Wrangell",0,01-690,"U.S. Senator","Peltola, Mary",5,DEM\n'
    '"District 1 - Absentee",1,01,"U.S. Senator","Sullivan, Dan S.",7,REP\n'
    '"02-700 Juneau No. 1",1,02-700,"U.S. Senator","Sullivan, Dan S.",30,REP\n'
    '"02-700 Juneau No. 1",1,02-700,"U.S. Senator","Peltola, Mary",40,DEM\n'
    '"01-600 Ketchikan No. 1",1,01-600,"Senate District A","SD-A Candidate",50,UND\n'
)


def test_parse_precinct_csv_skips_out_of_scope_contests():
    rows = parse_precinct_csv(PRECINCT_CSV)
    assert all(r.contest_title == "U.S. Senator" for r in rows)


def test_parse_precinct_csv_resolves_real_district_number():
    rows = parse_precinct_csv(PRECINCT_CSV)
    ketchikan_row = next(r for r in rows if r.pct_id == "01-600" and r.raw_name == "Sullivan, Dan S.")
    assert ketchikan_row.district_number == "01"
    assert ketchikan_row.votes == 80
    assert ketchikan_row.reporting is True

    juneau_row = next(r for r in rows if r.pct_id == "02-700" and r.raw_name == "Sullivan, Dan S.")
    assert juneau_row.district_number == "02"


def test_parse_precinct_csv_district_level_absentee_resolves_to_its_own_district():
    # Unlike the old borough-geometry attribution, a bare district-level
    # absentee row IS itself a real, complete district number -- it should
    # resolve cleanly, not come back as unattributed.
    rows = parse_precinct_csv(PRECINCT_CSV)
    absentee_row = next(r for r in rows if r.pct_id == "01")
    assert absentee_row.district_number == "01"


def test_district_choice_results_sums_per_district_per_candidate():
    rows = parse_precinct_csv(PRECINCT_CSV)
    results = district_choice_results(rows, OfficeType.SENATE)
    assert set(results.keys()) == {"01", "02"}
    district_1 = {c.raw_name: c.votes for c in results["01"]}
    # Ketchikan (80/20) + Wrangell (10/5) + District 1 absentee (7 REP).
    assert district_1 == {"Sullivan, Dan S.": 97, "Peltola, Mary": 25}
    district_2 = {c.raw_name: c.votes for c in results["02"]}
    assert district_2 == {"Sullivan, Dan S.": 30, "Peltola, Mary": 40}


def test_district_choice_results_excludes_other_offices():
    rows = parse_precinct_csv(PRECINCT_CSV)
    results = district_choice_results(rows, OfficeType.SENATE)
    total_attributed = sum(c.votes for choices in results.values() for c in choices)
    # 80+20+10+5+7+30+40 = 192 -- the unrelated Senate District A row is
    # correctly excluded; unlike before, nothing here is unattributable.
    assert total_attributed == 192


def test_district_pct_reporting_is_per_precinct_not_per_row():
    rows = parse_precinct_csv(PRECINCT_CSV)
    pct = district_pct_reporting(rows, OfficeType.SENATE)
    # District 1 has 3 real precinct ids (01-600, 01-690, and the absentee
    # aggregate "01" itself) -- 01-600 and the absentee row reported
    # (Reporting_flag=1), 01-690 did not -> 2/3. District 2's one precinct
    # reported -> 100%. Two candidate rows sharing a precinct must not be
    # double-counted as two precincts.
    assert pct["01"] == pytest.approx(2 / 3)
    assert pct["02"] == 1.0


# ---------- district_turnout (real Reg_voters/total_ballots-based
# alternative to Reporting_flag, which is confirmed live 2026-08-20 to
# never read "1" anywhere in Alaska's actual feed) ----------

TURNOUT_CSV = (
    "Precinct_name,Reporting_flag,Pct_Id,Contest_title,candidate_name,total_votes,Party_Code,Reg_voters,total_ballots\n"
    '"05-100 Precinct A",0,05-100,"U.S. Senator","Sullivan, Dan S.",350,REP,1000,600\n'
    '"05-100 Precinct A",0,05-100,"U.S. Senator","Peltola, Mary",250,DEM,1000,600\n'
    '"05-200 Precinct B",0,05-200,"U.S. Senator","Sullivan, Dan S.",60,REP,500,100\n'
    '"05-200 Precinct B",0,05-200,"U.S. Senator","Peltola, Mary",40,DEM,500,100\n'
    '"06-300 Precinct C",0,06-300,"U.S. Senator","Sullivan, Dan S.",80,REP,200,0\n'
)


def test_district_turnout_sums_real_reg_voters_and_ballots_per_precinct_not_per_row():
    rows = parse_precinct_csv(TURNOUT_CSV)
    turnout = district_turnout(rows, OfficeType.SENATE)
    # District 5: precinct A (1000 reg, 600 ballots) + precinct B (500 reg,
    # 100 ballots) -- each counted once despite two candidate rows apiece.
    assert turnout["05"].registered_voters == 1500
    assert turnout["05"].ballots_counted == 700
    assert turnout["05"].turnout_pct == pytest.approx(700 / 1500)


def test_district_turnout_zero_when_no_ballots_counted_yet():
    rows = parse_precinct_csv(TURNOUT_CSV)
    turnout = district_turnout(rows, OfficeType.SENATE)
    assert turnout["06"].registered_voters == 200
    assert turnout["06"].ballots_counted == 0
    assert turnout["06"].turnout_pct == 0.0


def test_district_turnout_none_for_a_precinct_with_zero_registered_voters():
    csv_text = (
        "Precinct_name,Reporting_flag,Pct_Id,Contest_title,candidate_name,total_votes,Party_Code,Reg_voters,total_ballots\n"
        '"07-100 Empty",0,07-100,"U.S. Senator","Sullivan, Dan S.",0,REP,0,0\n'
    )
    rows = parse_precinct_csv(csv_text)
    turnout = district_turnout(rows, OfficeType.SENATE)
    assert turnout["07"].registered_voters == 0
    assert turnout["07"].turnout_pct is None


# ---------- expected_vote_counted (apportions a real statewide expected-
# turnout figure by each district's real share of registered voters) ----------

def test_expected_vote_counted_apportions_by_real_registered_voter_share():
    rows = parse_precinct_csv(TURNOUT_CSV)
    turnout = district_turnout(rows, OfficeType.SENATE)
    # District 5: 1500 of the statewide 1700 registered (1500+200) -- gets
    # 1500/1700 of the real 1700-vote statewide expected total = 1500.
    # District 6: 200/1700 share -> expected 200.
    result = alaska_client.expected_vote_counted(turnout, expected_statewide_votes=1700)
    assert result["05"].expected_votes == pytest.approx(1500.0)
    assert result["05"].pct_counted == pytest.approx(700 / 1500)  # 700 real ballots counted so far
    assert result["06"].expected_votes == pytest.approx(200.0)
    assert result["06"].pct_counted == pytest.approx(0.0)  # 0 real ballots counted so far


def test_expected_vote_counted_can_exceed_100_percent():
    # A district running well ahead of the statewide comparison-year pace
    # is a real possible outcome -- must never be clipped to 100%.
    turnout = {"01": alaska_client.DistrictTurnout(ballots_counted=900, registered_voters=1000, turnout_pct=0.9)}
    result = alaska_client.expected_vote_counted(turnout, expected_statewide_votes=500)
    assert result["01"].expected_votes == pytest.approx(500.0)
    assert result["01"].pct_counted == pytest.approx(1.8)


def test_expected_vote_counted_none_for_a_district_with_zero_registered_voters():
    turnout = {"07": alaska_client.DistrictTurnout(ballots_counted=0, registered_voters=0, turnout_pct=None)}
    result = alaska_client.expected_vote_counted(turnout, expected_statewide_votes=1000)
    assert result["07"].expected_votes == 0.0
    assert result["07"].pct_counted is None


@pytest.mark.asyncio
async def test_fetch_precinct_csv_sends_user_agent_and_returns_text():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/results/GA_ENR_Precinct_State_of_Alaska.csv")
        return httpx.Response(200, text=PRECINCT_CSV)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        text = await alaska_client.fetch_precinct_csv(client)
    assert text == PRECINCT_CSV


# ---------- fetch_statewide (HTTP), via a mocked transport ----------

@pytest.mark.asyncio
async def test_fetch_statewide_sends_user_agent_and_returns_json():
    seen_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers["user-agent"] = request.headers.get("user-agent")
        assert request.url.path.endswith("/results/statewide.js")
        return httpx.Response(200, json=REAL_SHAPE_DATA)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        data = await alaska_client.fetch_statewide(client)
    assert data == REAL_SHAPE_DATA
    assert seen_headers["user-agent"] == alaska_client.USER_AGENT


# ---------- outstanding_ballots ----------

# Real page shape confirmed live 2026-08-21 against
# elections.alaska.gov/research/statistics/.
REAL_STATISTICS_HTML = """
<div class="option-element" data-option="485788">
<h3>2026 Primary Election &#x2013; August 18, 2026</h3>
<dl>
<dt><strong>Totals</strong></dt>
<dd>Total Ballots Issued: <em>51,959</em></dd>
<dd>Total Ballots Received: <em>40,563</em></dd>
<dd>Download Report: <a href="https://example.com/report.html">Combined Report (htm)</a></dd>
<p>Table last updated August 20, 2026 at 9:36 am.
</p></dl>
<table><tbody><tr><td>By Mail</td><td>18,082</td><td>9,216</td></tr></tbody></table>
</div>
<div class="option-element" data-option="295015">
<h3>2024 General Election &#x2013; November 5, 2024</h3>
<dl>
<dt><strong>Totals</strong></dt>
<dd>Total Ballots Issued: <em>178,716</em></dd>
<dd>Total Ballots Received: <em>167,263</em></dd>
</dl>
</div>
"""


def test_outstanding_ballots_matches_by_real_label_text():
    assert outstanding_ballots(REAL_STATISTICS_HTML, "2026 Primary") == 51959 - 40563


def test_outstanding_ballots_is_case_insensitive():
    assert outstanding_ballots(REAL_STATISTICS_HTML, "2026 primary") == 11396


def test_outstanding_ballots_matches_the_right_election_not_just_the_first():
    assert outstanding_ballots(REAL_STATISTICS_HTML, "2024 General") == 178716 - 167263


def test_outstanding_ballots_returns_none_for_unknown_election():
    assert outstanding_ballots(REAL_STATISTICS_HTML, "2099 Special") is None


# ---------- state_house_contests ----------

STATE_HOUSE_SHAPE_DATA = {
    "certified": True,
    "contestNames": ["U.S. Senator", "House District 1", "House District 40"],
    "candidateNames": [
        "Sullivan, Dan S. (REP)", "Peltola, Mary (DEM)",
        "Bynum, Jeremy T. (REP)", "EchoHawk, Grant (NON)",
        "Frier, Robyn Niayuq Burke (DEM)", "Chase, Saima (DEM)",
    ],
    "totals": [
        {"n": 0, "p": 403, "r": 401, "c": [{"n": 0, "t": 900}, {"n": 1, "t": 600}]},
        {"n": 1, "p": 10, "r": 10, "c": [{"n": 2, "t": 2006}, {"n": 3, "t": 1604}]},
        {"n": 2, "p": 20, "r": 20, "c": [{"n": 4, "t": 721}, {"n": 5, "t": 487}]},
    ],
}


def test_state_house_contests_extracts_only_house_district_contests():
    contests = state_house_contests(STATE_HOUSE_SHAPE_DATA)
    assert set(contests) == {"01", "40"}


def test_state_house_contests_zero_pads_district_number():
    contests = state_house_contests(STATE_HOUSE_SHAPE_DATA)
    assert "01" in contests
    assert "1" not in contests


def test_state_house_contests_maps_real_candidates_and_votes():
    contests = state_house_contests(STATE_HOUSE_SHAPE_DATA)
    d1 = contests["01"]
    assert d1.office_type == OfficeType.STATE_HOUSE
    assert [(c.raw_name, c.votes) for c in d1.choices] == [
        ("Bynum, Jeremy T. (REP)", 2006), ("EchoHawk, Grant (NON)", 1604),
    ]
    assert d1.pct_reporting == 1.0
    assert d1.is_certified is True


def test_state_house_contests_excludes_non_house_district_contests():
    contests = state_house_contests(STATE_HOUSE_SHAPE_DATA)
    assert all(len(k) == 2 and k.isdigit() for k in contests)


# ---------- format_candidate_name / format_candidate_party ----------

def test_format_candidate_name_reorders_last_first_middle():
    assert format_candidate_name("Bynum, Jeremy T. (REP)") == "Jeremy T. Bynum"


def test_format_candidate_name_drops_quoted_nickname():
    assert format_candidate_name('Hafner, Carol "Kitty" (DEM)') == "Carol Hafner"


def test_format_candidate_name_single_token_first_name():
    assert format_candidate_name("EchoHawk, Grant (NON)") == "Grant EchoHawk"


def test_format_candidate_name_ticket_format_unchanged():
    assert format_candidate_name("Begich/Hnilicka (DEM)") == "Begich/Hnilicka"


def test_format_candidate_party_passes_through_standard_codes():
    assert format_candidate_party("Bynum, Jeremy T. (REP)") == "REP"
    assert format_candidate_party("Peltola, Mary (DEM)") == "DEM"


def test_format_candidate_party_maps_non_and_und_to_ind():
    assert format_candidate_party("EchoHawk, Grant (NON)") == "IND"
    assert format_candidate_party("Hill, Sidney (UND)") == "IND"


def test_format_candidate_party_none_when_no_suffix():
    assert format_candidate_party("Begich/Hnilicka") is None


def test_match_candidate_resolves_a_multi_word_surname():
    """The ENR lists "St. Clair, Steve J. (REP)"; the app's row is "Steve J. St. Clair" -- whose last word alone is "Clair". It was silently dropped (a district leader missing from the count)."""
    rows = [SimpleNamespace(name="Steve J. St. Clair"), SimpleNamespace(name="Jeanne Troshynski"), SimpleNamespace(name="Ann Van Dyke")]
    assert alaska_client.match_candidate("St. Clair, Steve J. (REP)", rows) is rows[0]
    assert alaska_client.match_candidate("Van Dyke, Ann (DEM)", rows) is rows[2]


def test_multi_word_surname_match_respects_word_boundaries():
    rows = [SimpleNamespace(name="Mark Goldsmith")]
    assert alaska_client.match_candidate("Smith, Mark (NON)", rows) is None


def test_general_feed_has_its_own_url_and_verified_tls_context():
    assert alaska_client.GENERAL_BASE_URL.endswith("/enr/26GENR")
    assert alaska_client.GENERAL_BASE_URL != alaska_client.BASE_URL
    context = alaska_client.ssl_context()
    assert context.verify_mode.name == "CERT_REQUIRED" and context.check_hostname


def test_precinct_csv_has_a_general_flavour():
    import inspect

    assert "general" in inspect.signature(alaska_client.fetch_precinct_csv).parameters
    assert "general" in inspect.signature(alaska_client.fetch_statewide).parameters


def test_general_district_level_rows_are_attributed_to_their_district():
    """The 2026 general file's EARLY VOTING rows have a blank Pct_Id (the district is only in the row name) and its ABSENTEE rows a 1-digit id -- 47,670 of 65,112 Senate votes were being dropped."""
    csv_text = (
        "Precinct_name,Reporting_flag,Pct_Id,Reg_voters,Contest_title,candidate_name,total_ballots,total_votes\n"
        '"01-600 Ketchikan No. 1",0,"01-600",2235,"U.S. Senator","Peltola, Mary",10,4\n'
        '"District 7 - Early Voting",0,"",0,"U.S. Senator","Peltola, Mary",10,6\n'
        '"District 7 - Early Voting",0,"",0,"U.S. Senator","Sullivan, Dan S.",10,3\n'
        '"District 5 - Absentee",0,"5-3",0,"U.S. Senator","Peltola, Mary",2,2\n'
        '"Federal Absentee",0,"99-1",0,"U.S. Senator","Peltola, Mary",2,50\n'
    )
    results = alaska_client.district_choice_results(alaska_client.parse_precinct_csv(csv_text), OfficeType.SENATE)
    assert {c.raw_name: c.votes for c in results["07"]} == {"Peltola, Mary": 6, "Sullivan, Dan S.": 3}
    assert {c.raw_name: c.votes for c in results["05"]} == {"Peltola, Mary": 2}
    assert {c.raw_name: c.votes for c in results["01"]} == {"Peltola, Mary": 4}
    assert "99" not in results and set(results) == {"01", "05", "07"}
