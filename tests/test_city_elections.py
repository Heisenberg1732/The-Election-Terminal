"""City mayoral elections still to come: the feed's contest and names are matched, and a race is called only as far as the city's own rule supports the feed's marks."""
import asyncio
from datetime import date
from types import SimpleNamespace

from app.models.election import ElectionType
from app.services import calendar_service, city_elections, declared_candidates_city, election_night_summary
from app.services.results_provider import RaceResultRecord

FIRST = SimpleNamespace(election_type=ElectionType.PRIMARY, party=None)
RUNOFF = SimpleNamespace(election_type=ElectionType.GENERAL, party=None)


def _rows(*votes_and_marks):
    return [RaceResultRecord(str(i), None, votes, 0, 0, False, None, candidate_id=i, network_call=marked) for i, (votes, marked) in enumerate(votes_and_marks, 1)]


def _decide(race, rule, *rows):
    return city_elections.decide(race, {"upcoming": {"rule": rule}}, _rows(*rows))


def test_a_majority_city_needs_more_than_half_or_two_marked():
    assert _decide(FIRST, "majority", (60, True), (40, False)) == {1: "winner"}
    assert _decide(FIRST, "majority", (40, True), (35, False), (25, False)) == {}                      # one mark, no majority
    assert _decide(FIRST, "majority", (40, True), (35, True), (25, False)) == {1: "advanced", 2: "advanced"}
    assert _decide(FIRST, "majority", (40, False), (35, False), (25, False)) == {}                     # no mark, no call, whatever the figures


def test_other_rules():
    assert _decide(FIRST, "forty_five", (46, True), (30, False), (24, False)) == {1: "winner"}
    assert _decide(FIRST, "forty_five", (44, True), (32, False), (24, False)) == {}
    assert _decide(FIRST, "top_two", (60, True), (30, False), (10, False)) == {}                        # first place alone settles nothing
    assert _decide(FIRST, "top_two", (60, True), (30, True), (10, False)) == {1: "advanced", 2: "advanced"}
    assert _decide(RUNOFF, "majority", (51, True), (49, False)) == {1: "winner"}
    assert _decide(RUNOFF, "majority", (51, False), (49, True)) == {}                                   # a mark on someone behind is not taken
    assert _decide(SimpleNamespace(election_type=ElectionType.PRIMARY, party="DEM"), "plurality", (35, True), (33, False), (32, False)) == {1: "winner"}


def test_feed_names_find_the_declared_candidate():
    held = [SimpleNamespace(name=n) for n in ("Brandon Johnson", "William J. Quinlan", "John Kelly", "Maria Pappas")]
    found = city_elections.match_names(['Brandon "BJ" Johnson', "Bill Quinlan", "Wendy Kelly", "Maria Pappas Jr."], held)
    assert {k: v.name for k, v in found.items()} == {'Brandon "BJ" Johnson': "Brandon Johnson", "Maria Pappas Jr.": "Maria Pappas"}


def test_only_the_one_mayoral_contest_of_that_city_and_day_is_taken():
    row = {"type": "Mayor", "province": "PA", "district": "Philadelphia", "election_date": "2027-05-18T04:00:00Z"}
    rows = [dict(row, id=1, election_name="Philadelphia Mayor Democratic Primary"), dict(row, id=2, election_name="Philadelphia Mayor Republican Primary"),
            dict(row, id=3, type="Sheriff", election_name="Philadelphia Sheriff Democratic Primary")]
    assert city_elections.find_contest(rows, "Philadelphia", "PA", date(2027, 5, 18), "REP") == 2
    assert city_elections.find_contest(rows, "Philadelphia", "PA", date(2027, 5, 18), None) is None
    assert city_elections.find_contest(rows, "Philadelphia", "MS", date(2027, 5, 18), "DEM") is None


def test_a_contest_is_matched_by_its_title_and_never_by_its_county():
    named = city_elections.names_city
    for title, city, state in [("City of Lubbock Mayor", "Lubbock", "TX"), ("Nevada City of Reno Mayor", "Reno", "NV"), ("Oklahoma City Mayor", "Oklahoma City", "OK"),
                               ("Mayor City of Lexington", "Lexington", "KY"), ("Nevada Mayor Henderson Nonpartisan Election", "Henderson", "NV"),
                               ("Los Angeles Mayor Open Primary", "Los Angeles", "CA"), ("Corpus Christi Mayor Runoff", "Corpus Christi", "TX")]:
        assert named(title, city, state), title
    for title, city, state in [("City of Slaton Mayor", "Lubbock", "TX"), ("Clay North Kansas City Mayor", "Kansas City", "MO"), ("El Reno Mayor", "Reno", "OK"),
                               ("DeSoto Mayor", "Dallas", "TX"), ("Mayor City of Earlington", "Arlington", "KY"), ("City Of Hendersonville Mayor", "Henderson", "NC"),
                               ("Jacksonville Beach Mayor", "Jacksonville", "FL")]:
        assert not named(title, city, state), title


def test_a_city_that_already_voted_is_never_read_from_the_feed():
    """Its file has no "upcoming" section: official figures are not to be overwritten by the feed's."""
    race = SimpleNamespace(id=1, office=SimpleNamespace(state_fips="91"), election_date=date(2026, 11, 3), election_type=ElectionType.GENERAL, party=None)
    assert city_elections.city_file(race) is None
    assert asyncio.run(city_elections.CityResultsProvider(today=date(2026, 12, 26)).fetch_results(race)) is None


def test_a_candidate_table_and_list_are_read():
    text = """== Candidates ==
=== Declared ===
{| class="wikitable"
!Candidate
!Office
|-
|[[Jane Roe]]<br>
|Alderwoman
|}
== Declined ==
* [[John Doe]], senator
"""
    assert [p.name for p in declared_candidates_city.article_people(text)] == ["Jane Roe"]


def _round(kind, people=0, party=None):
    return SimpleNamespace(election_type=kind, party=party, is_runoff=False, office_id=1, office=SimpleNamespace(state_fips="A2"), election_date=date(2027, 2, 16),
                           candidates=[SimpleNamespace(withdrawn=False)] * people)


def test_a_runoff_nobody_is_in_never_stands_for_the_seat():
    first, listed, filled = _round(ElectionType.PRIMARY, 5), _round(ElectionType.GENERAL), _round(ElectionType.GENERAL, 2)
    assert election_night_summary.displayed_general([first, listed]) == [first]          # before, during, and after an outright win
    assert election_night_summary.displayed_general([first, filled]) == [filled]
    assert calendar_service.without_empty_runoffs([first, listed]) == [first]
    primaries = [_round(ElectionType.PRIMARY, 3, "DEM"), _round(ElectionType.GENERAL)]   # a partisan city's general is not a runoff
    assert calendar_service.without_empty_runoffs(primaries) == primaries


def test_a_winner_of_no_stated_party_is_neither_a_hold_nor_a_flip():
    race = SimpleNamespace(office=SimpleNamespace(state_fips="C5"), candidates=[SimpleNamespace(id=1, party="NP"), SimpleNamespace(id=2, party="DEM")])
    assert election_night_summary._winner_party_unstated(race, 1)
    assert not election_night_summary._winner_party_unstated(race, 2)


def test_a_party_label_closing_a_list_entry_is_read():
    text = """== Candidates ==
* [[Jane Roe]], councilmember ''(Democratic)''
* John Doe, loser of the 2023 Republican primary
* Ann Lee, chair of the county [[Republican Party (United States)|Republicans]] (Republican)
"""
    assert declared_candidates_city.labelled_parties(text) == {"janeroe": "DEM", "annlee": "REP"}


def test_a_ranked_choice_or_five_district_city_takes_the_counts_own_mark():
    # first choices (or the citywide total) do not settle these: the winner may trail there
    assert _decide(RUNOFF, "ranked", (41, False), (39, True), (20, False)) == {2: "winner"}
    assert _decide(RUNOFF, "ranked", (41, False), (39, False), (20, False)) == {}
    assert _decide(FIRST, "districts", (45, False), (40, True), (15, False)) == {2: "winner"}
    assert _decide(FIRST, "districts", (45, True), (40, True), (15, False)) == {1: "advanced", 2: "advanced"}
    assert _decide(RUNOFF, "districts", (52, True), (48, False)) == {1: "winner"}


def test_a_ranked_choice_citys_side_tally_is_not_taken_for_the_contest():
    row = {"type": "Mayor", "province": "CA", "election_date": "2028-11-07T04:00:00Z"}
    rows = [dict(row, id=1, election_name="City of Oakland Mayor"), dict(row, id=2, election_name="City of Oakland Mayor Ranked Choice Voting")]
    assert city_elections.find_contest(rows, "Oakland", "CA", date(2028, 11, 7), None) == 1
    assert city_elections.find_contest(rows[1:], "Oakland", "CA", date(2028, 11, 7), None) == 2      # listed alone, its figures are still shown
    named = city_elections.names_city
    for title, city, state in [("St. Paul Mayor First Choice", "St. Paul", "MN"), ("Saint Paul Mayor", "St. Paul", "MN"), ("City and County of Honolulu Mayor", "Honolulu", "HI"),
                               ("City and County of San Francisco Mayor", "San Francisco", "CA"), ("Arizona City of Glendale Mayor", "Glendale", "AZ")]:
        assert named(title, city, state), title
    assert not named("West St. Paul Mayor", "St. Paul", "MN")


def test_an_article_title_is_also_asked_with_the_comma_after_its_state():
    titles = declared_candidates_city.titles_of({"upcoming": {"article": "2028 Portland, Oregon mayoral election"}})
    assert titles == ["2028 Portland, Oregon mayoral election", "2028 Portland, Oregon, mayoral election"]
    assert declared_candidates_city.titles_of({"upcoming": {"article": "2028 Tulsa mayoral election"}}) == ["2028 Tulsa mayoral election"]
