from app.services import algeria_client as client
from tests.fixtures.algeria_general_election import ALGERIA_WIKITEXT


def test_parses_real_parties_from_results_template():
    parties = client.parse_results(ALGERIA_WIKITEXT)
    names = {p.name for p in parties}
    assert "National Liberation Front" in names
    assert "Movement of Society for Peace" in names
    assert "Socialist Forces Front" in names
    assert "Minor independent lists that won seats" in names


def test_excludes_other_parties_aggregate_bucket():
    parties = client.parse_results(ALGERIA_WIKITEXT)
    names = {p.name for p in parties}
    assert "Other parties and independent lists" not in names
    assert len(parties) == 4


def test_merges_leader_and_baseline_by_plain_index():
    parties = {p.name: p for p in client.parse_results(ALGERIA_WIKITEXT)}
    fln = parties["National Liberation Front"]
    assert fln.leader == "Abdelkrim Benmbarek"
    assert fln.pct == 17.57
    assert fln.last_election_seats == 98
    assert fln.votes == 736395
    assert fln.seats == 91
    assert fln.seat_change == -7


def test_resolves_interlanguage_link_leader():
    parties = {p.name: p for p in client.parse_results(ALGERIA_WIKITEXT)}
    assert parties["Movement of Society for Peace"].leader == "Abdelaali Hassani Cherif"


def test_new_party_has_no_seat_change_or_baseline():
    parties = {p.name: p for p in client.parse_results(ALGERIA_WIKITEXT)}
    ffs = parties["Socialist Forces Front"]
    assert ffs.seat_change is None
    assert ffs.last_election_seats is None


def test_independents_bucket_has_no_leader():
    parties = {p.name: p for p in client.parse_results(ALGERIA_WIKITEXT)}
    independents = parties["Minor independent lists that won seats"]
    assert independents.leader is None
    assert independents.seats == 33
    assert independents.seat_change == -51


def test_parses_election_summary():
    summary = client.parse_summary(ALGERIA_WIKITEXT)
    assert summary.electorate == 24727041
    assert summary.valid_votes == 4190511
    assert summary.invalid_votes == 972319
    assert summary.turnout_pct == 20.88


def test_no_results_template_returns_empty_list():
    assert client.parse_results("no template here") == []
