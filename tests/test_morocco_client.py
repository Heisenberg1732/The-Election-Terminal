from app.services import morocco_client as client
from tests.fixtures.morocco_general_election import (
    MOROCCO_WIKITEXT,
    MOROCCO_WIKITEXT_WITH_RESULTS,
)


def test_parses_all_real_parties_from_results_template():
    parties = client.parse_results(MOROCCO_WIKITEXT)
    numbers = [p.number for p in parties]
    assert numbers == sorted(numbers)
    names = {p.name for p in parties}
    assert "National Rally of Independents" in names
    assert "Authenticity and Modernity Party" in names
    assert "Constitutional Union" in names
    assert "Party of Progress and Socialism" in names
    assert "Left Alliance" in names


def test_matches_leader_by_wikilink_target_despite_index_mismatch():
    """The real page's own infobox and results template disagree on
    party numbering for several real parties (Constitutional Union is
    real party7 in the infobox but real party6 in the results template)
    -- this must not silently attach one party's own leader to a
    different party's name."""
    parties = {p.name: p for p in client.parse_results(MOROCCO_WIKITEXT)}
    assert parties["Constitutional Union"].leader == "Mohamed Joudar"
    assert parties["Party of Progress and Socialism"].leader == "Nabil Benabdallah"
    assert parties["Left Alliance"].leader == "Collective leadership"
    assert parties["National Rally of Independents"].leader == "Mohamed Chaouki"
    assert parties["Authenticity and Modernity Party"].leader == "Fatima Ezzahra El Mansouri"


def test_party_with_no_infobox_entry_has_no_leader():
    parties = {p.name: p for p in client.parse_results(MOROCCO_WIKITEXT)}
    assert parties["Equity Party"].leader is None


def test_resolves_interlanguage_link_party_name():
    parties = {p.name: p for p in client.parse_results(MOROCCO_WIKITEXT)}
    assert "Moroccan Greens Party" in parties


def test_blank_results_parse_as_none_not_zero():
    parties = {p.name: p for p in client.parse_results(MOROCCO_WIKITEXT)}
    rni = parties["National Rally of Independents"]
    assert rni.regional_votes is None
    assert rni.regional_seats is None
    assert rni.local_votes is None
    assert rni.local_seats is None
    assert rni.total_seats is None
    assert rni.seat_change is None


def test_declared_results_parse_correctly_once_filled_in():
    parties = {p.name: p for p in client.parse_results(MOROCCO_WIKITEXT_WITH_RESULTS)}
    rni = parties["National Rally of Independents"]
    assert rni.regional_votes == 3900000
    assert rni.regional_seats == 28
    assert rni.local_votes == 4100000
    assert rni.local_seats == 75
    assert rni.total_seats == 103
    assert rni.seat_change == 1


def test_parses_real_electorate_figure():
    assert client.parse_electorate(MOROCCO_WIKITEXT) == 15801162


def test_no_results_template_returns_empty_list():
    assert client.parse_results("no template here") == []
