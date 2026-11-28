from app.services import kazakhstan_client as client
from tests.fixtures.kazakhstan_general_election import KAZAKHSTAN_WIKITEXT


def test_parses_named_parties_from_national_template():
    parties = client.parse_national_results(KAZAKHSTAN_WIKITEXT)
    named = {p.name for p in parties if p.is_party}
    assert named == {"Ädilet", "Auyl", "Aq Jol"}


def test_parses_leader_for_named_parties():
    parties = {p.name: p for p in client.parse_national_results(KAZAKHSTAN_WIKITEXT)}
    assert parties["Ädilet"].leader == "Aibek Dädebai"
    assert parties["Auyl"].leader == "Qairat Aituğanov"
    assert parties["Aq Jol"].leader == "Dania Espaeva"


def test_against_all_row_is_not_a_party():
    parties = {p.name: p for p in client.parse_national_results(KAZAKHSTAN_WIKITEXT)}
    against_all = parties["Against all"]
    assert against_all.is_party is False
    assert against_all.votes == 230446
    assert against_all.seats == 0


def test_new_party_seat_change_is_none():
    parties = {p.name: p for p in client.parse_national_results(KAZAKHSTAN_WIKITEXT)}
    assert parties["Ädilet"].seat_change is None
    assert parties["Ädilet"].seats == 110


def test_parses_electorate_and_invalid_votes():
    assert client.parse_electorate(KAZAKHSTAN_WIKITEXT) == 12623289
    assert client.parse_invalid_votes(KAZAKHSTAN_WIKITEXT) == 177606


def test_parses_region_rows_excluding_total():
    regions = client.parse_region_results(KAZAKHSTAN_WIKITEXT)
    names = {r.name for r in regions}
    assert names == {"Abai Region", "Qyzylorda Region"}


def test_nowrap_wrapped_region_name_not_corrupted():
    regions = {r.name: r for r in client.parse_region_results(KAZAKHSTAN_WIKITEXT)}
    assert "Qyzylorda Region" in regions


def test_region_percent_signs_are_stripped_to_floats():
    regions = {r.name: r for r in client.parse_region_results(KAZAKHSTAN_WIKITEXT)}
    abai = regions["Abai Region"]
    assert abai.turnout_pct == 81.26
    assert abai.party_pct["ADILET"] == 76.71


def test_region_votes_and_winner():
    regions = {r.name: r for r in client.parse_region_results(KAZAKHSTAN_WIKITEXT)}
    abai = regions["Abai Region"]
    assert abai.party_votes["ADILET"] == 247657
    assert abai.party_votes["AGAINST_ALL"] == 5850
    assert abai.winner == "ADILET"
    assert abai.registered_voters == 402920
    assert abai.invalid_blank == 4544


def test_sortbottom_total_row_never_returned_as_a_region():
    regions = client.parse_region_results(KAZAKHSTAN_WIKITEXT)
    names = {r.name for r in regions}
    assert "Kazakhstan" not in names
    assert len(regions) == 2


def test_no_results_template_returns_empty_list():
    assert client.parse_national_results("no template here") == []


def test_no_region_section_returns_empty_list():
    assert client.parse_region_results("no section here") == []
