from app.services import antigua_client as client
from tests.fixtures.antigua_general_election import ANTIGUA_WIKITEXT


def test_parses_national_results():
    parties = client.parse_national_results(ANTIGUA_WIKITEXT)
    names = {p.name for p in parties}
    assert names == {
        "Antigua and Barbuda Labour Party",
        "United Progressive Party",
        "Barbuda People's Movement",
        "Independents",
    }
    ablp = next(p for p in parties if p.name == "Antigua and Barbuda Labour Party")
    assert ablp.votes == 23818
    assert ablp.seats == 15
    assert ablp.seat_change == 6


def test_parses_leader_for_each_of_the_top_3_parties():
    parties = {p.name: p for p in client.parse_national_results(ANTIGUA_WIKITEXT)}
    assert parties["Antigua and Barbuda Labour Party"].leader == "Gaston Browne"
    assert parties["United Progressive Party"].leader == "Jamale Pringle"
    assert parties["Barbuda People's Movement"].leader == "Trevor Walker"


def test_independents_has_no_leader():
    parties = {p.name: p for p in client.parse_national_results(ANTIGUA_WIKITEXT)}
    assert parties["Independents"].leader is None


def test_negative_seat_change_parses_with_en_dash():
    parties = {p.name: p for p in client.parse_national_results(ANTIGUA_WIKITEXT)}
    assert parties["United Progressive Party"].seat_change == -5


def test_parses_electorate_and_invalid_votes():
    assert client.parse_electorate(ANTIGUA_WIKITEXT) == 63313
    assert client.parse_invalid_votes(ANTIGUA_WIKITEXT) == 332


def test_parses_all_constituency_rows():
    rows = client.parse_constituency_results(ANTIGUA_WIKITEXT)
    assert len(rows) == 3
    names = {r.name for r in rows}
    assert names == {"All Saints East & St. Luke", "Barbuda", "St. George"}


def test_piped_wikilink_name_not_corrupted_by_style_prefix():
    rows = {r.name: r for r in client.parse_constituency_results(ANTIGUA_WIKITEXT)}
    assert "St. George" in rows
    assert "Barbuda" in rows


def test_bold_cell_marks_the_real_winner():
    rows = {r.name: r for r in client.parse_constituency_results(ANTIGUA_WIKITEXT)}
    assert rows["All Saints East & St. Luke"].winner == "UPP"
    assert rows["Barbuda"].winner == "BPM"
    assert rows["St. George"].winner == "ABLP"


def test_en_dash_cell_means_party_not_contested_not_zero():
    rows = {r.name: r for r in client.parse_constituency_results(ANTIGUA_WIKITEXT)}
    barbuda = rows["Barbuda"]
    assert "UPP" not in barbuda.party_votes
    assert "UPP" not in barbuda.party_pct


def test_constituency_votes_and_total():
    rows = {r.name: r for r in client.parse_constituency_results(ANTIGUA_WIKITEXT)}
    st_george = rows["St. George"]
    assert st_george.party_votes == {"ABLP": 2198, "UPP": 1359, "IND": 58}
    assert st_george.total_votes == 3615


def test_no_results_template_returns_empty_list():
    assert client.parse_national_results("no template here") == []


def test_no_by_constituency_section_returns_empty_list():
    assert client.parse_constituency_results("no section here") == []
