import json

from app.models.election import OfficeType
from app.services import oklahoma_client


def test_parse_login_token_strips_leading_stray_character():
    # Real login response is a JSON string whose first char the site's own
    # JS discards via .substring(1) -- see module docstring.
    raw = json.dumps("YeyJhbGciOiJIUzI1NiJ9.payload.sig")
    assert oklahoma_client.parse_login_token(raw) == "eyJhbGciOiJIUzI1NiJ9.payload.sig"


def test_county_codes_pairs_options_and_values_skipping_blanks():
    config = {"counties": {"Options": ["", "", "Adair", "Alfalfa"], "Values": ["", "", "01", "02"]}}
    assert oklahoma_client.county_codes(config) == {"01": "Adair", "02": "Alfalfa"}


def _sw_payload():
    return {
        "races": [
            {
                "raceID": 12001, "raceTitle": "FOR GOVERNOR", "raceTitle2": "Republican",
                "raceCandidates": [{"candName": "GENTNER DRUMMOND"}, {"candName": "MIKE MAZZEI"}],
            },
            {
                "raceID": 13001, "raceTitle": "FOR GOVERNOR", "raceTitle2": "Democrat",
                "raceCandidates": [{"candName": "JOY HOFMEISTER"}],
            },
            {
                "raceID": 12011, "raceTitle": "FOR UNITED STATES REPRESENTATIVE DISTRICT 01",
                "raceTitle2": "Republican",
                "raceCandidates": [{"candName": "MARK TEDFORD"}, {"candName": "JACKSON LAHMEYER"}],
            },
        ],
        "results": [
            {
                "raceID": 12001, "totalPrecincts": 100, "reportingPrecincts": 100, "reportingPercent": 100.0,
                "candResults": [{"totalVotes": 600}, {"totalVotes": 400}],
            },
            {
                "raceID": 13001, "totalPrecincts": 100, "reportingPrecincts": 50, "reportingPercent": 50.0,
                "candResults": [{"totalVotes": 900}],
            },
            {
                "raceID": 12011, "totalPrecincts": 40, "reportingPrecincts": 40, "reportingPercent": 100.0,
                "candResults": [{"totalVotes": 230}, {"totalVotes": 187}],
            },
        ],
    }


def test_parse_races_and_results_pairs_by_race_id_not_index():
    paired = oklahoma_client.parse_races_and_results(_sw_payload())
    assert len(paired) == 3
    gov_rep_race, gov_rep_result = paired[0]
    assert gov_rep_race.race_id == 12001
    assert gov_rep_race.candidates == ("GENTNER DRUMMOND", "MIKE MAZZEI")
    assert gov_rep_result.cand_votes == (600, 400)
    assert gov_rep_result.reporting_percent == 1.0


def test_parse_races_and_results_drops_a_race_on_candidate_count_mismatch():
    data = _sw_payload()
    data["results"][0]["candResults"] = [{"totalVotes": 600}]  # now only 1 vs 2 real candidates
    paired = oklahoma_client.parse_races_and_results(data)
    race_ids = {r.race_id for r, _ in paired}
    assert 12001 not in race_ids
    assert {13001, 12011} <= race_ids


def test_parse_races_and_results_drops_a_race_missing_from_results():
    data = _sw_payload()
    data["results"] = [r for r in data["results"] if r["raceID"] != 13001]
    paired = oklahoma_client.parse_races_and_results(data)
    assert {r.race_id for r, _ in paired} == {12001, 12011}


def test_match_race_governor_by_office_and_party():
    races = [r for r, _ in oklahoma_client.parse_races_and_results(_sw_payload())]
    rep = oklahoma_client.match_race(races, OfficeType.GOVERNOR, "REP", None)
    dem = oklahoma_client.match_race(races, OfficeType.GOVERNOR, "DEM", None)
    assert rep is not None and rep.race_id == 12001
    assert dem is not None and dem.race_id == 13001


def test_match_race_house_requires_matching_district_number():
    races = [r for r, _ in oklahoma_client.parse_races_and_results(_sw_payload())]
    d1 = oklahoma_client.match_race(races, OfficeType.HOUSE, "REP", "01")
    d2 = oklahoma_client.match_race(races, OfficeType.HOUSE, "REP", "02")
    assert d1 is not None and d1.race_id == 12011
    assert d2 is None


def test_match_race_returns_none_when_state_senate_would_also_match_united_states_senator_prefix():
    # A real risk: "FOR STATE SENATOR DISTRICT 2" must never be conflated
    # with "FOR UNITED STATES SENATOR" just because both contain "SENATOR".
    races = [r for r, _ in oklahoma_client.parse_races_and_results({
        "races": [
            {"raceID": 1, "raceTitle": "FOR STATE SENATOR DISTRICT 2", "raceTitle2": "Republican",
             "raceCandidates": [{"candName": "A"}, {"candName": "B"}]},
        ],
        "results": [
            {"raceID": 1, "totalPrecincts": 1, "reportingPrecincts": 1, "reportingPercent": 100.0,
             "candResults": [{"totalVotes": 1}, {"totalVotes": 1}]},
        ],
    })]
    assert oklahoma_client.match_race(races, OfficeType.SENATE, "REP", None) is None


def test_match_candidate_names_is_case_and_punctuation_insensitive():
    api_names = ("GENTNER DRUMMOND", "N'KIYLA JASMINE THOMAS", "UNKNOWN WRITE-IN")
    db_names = ["Gentner Drummond", "N'Kiyla Jasmine Thomas", "Someone Else"]
    result = oklahoma_client.match_candidate_names(api_names, db_names)
    assert result == {"GENTNER DRUMMOND": "Gentner Drummond", "N'KIYLA JASMINE THOMAS": "N'Kiyla Jasmine Thomas"}


def test_is_supported_office():
    assert oklahoma_client.is_supported_office(OfficeType.SENATE)
    assert oklahoma_client.is_supported_office(OfficeType.GOVERNOR)
    assert oklahoma_client.is_supported_office(OfficeType.HOUSE)
    assert not oklahoma_client.is_supported_office(OfficeType.ATTORNEY_GENERAL)
