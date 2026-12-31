"""The seats-up bar's baseline: parties are found by name, whatever order the infobox lists them in (offline)."""
from app.services.us_house_balance_client import parse_house_balance
from app.services.us_senate_balance_client import parse_senate_balance

REP = "| party{n} = Republican Party (United States)\n| seats_before{n} = '''53'''\n| 1data{n} = '''22'''\n"
DEM = "| party{n} = Democratic Party (United States)\n| seats_before{n} = 45{{{{efn|x}}}}\n| 1data{n} = 13\n"
IND = "| party4 = Independent politician\n| seats_before4 = 2\n| 1data4 = 0\n"
HEAD = "{{Infobox election\n| seats_for_election = 35{{efn|y}}\n| majority_seats = 51\n"


def senate(first, second):
    return parse_senate_balance(HEAD + first.format(n=1) + second.format(n=2) + IND + "}}")


def test_either_order_gives_the_same_baseline():
    for box in (senate(REP, DEM), senate(DEM, REP)):
        assert (box.republican_before, box.republican_up, box.republican_not_up) == (53, 22, 31)
        assert (box.democratic_caucus_before, box.democratic_caucus_up, box.democratic_caucus_not_up) == (47, 13, 34)


def test_a_box_that_does_not_name_both_parties_is_not_guessed():
    assert senate(REP, REP) is None


def test_house_order():
    box = parse_house_balance("{{Infobox election\n| majority_seats = 218\n| party1 = Democratic Party\n| seats_before1 = 214\n| party2 = Republican Party\n| seats_before2 = 218\n}}")
    assert (box.republican_caucus_before, box.democratic_before) == (218, 214)


def test_independents_counted_twice_are_not_added_to_a_hundred_seats():
    box = senate(REP, DEM.replace("45{{{{efn|x}}}}", "47{{{{efn|x}}}}"))
    assert (box.total_seats, box.democratic_caucus_before, box.democratic_caucus_up, box.democratic_caucus_not_up) == (100, 47, 13, 34)
    assert senate(REP, DEM.replace("45{{{{efn|x}}}}", "60{{{{efn|x}}}}")) is None
