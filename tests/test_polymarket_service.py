import json

from app.services import polymarket_service as pm


class FakeCandidate:
    def __init__(self, id, name, party):
        self.id = id
        self.name = name
        self.party = party


def _market(title, volume, yes_price):
    return {
        "groupItemTitle": title,
        "volumeNum": volume,
        "outcomes": json.dumps(["Yes", "No"]),
        "outcomePrices": json.dumps([str(yes_price), str(1 - yes_price)]),
    }


def test_last_name_match_basic():
    candidates = [FakeCandidate(1, "Mike Collins", "REP"), FakeCandidate(2, "Jon Ossoff", "DEM")]
    event = {"markets": [_market("Mike Collins (R)", 900, 0.44), _market("Jon Ossoff (D)", 1000, 0.56)]}
    matches = pm.match_markets_to_candidates(event, candidates)
    by_name = {c.name: prob for c, _title, prob, _vol, _market in matches}
    assert by_name == {"Mike Collins": 0.44, "Jon Ossoff": 0.56}


def test_party_title_fallback_when_unambiguous():
    candidates = [FakeCandidate(1, "Doug Jones", "DEM"), FakeCandidate(2, "Tommy Tuberville", "REP")]
    event = {"markets": [_market("Democrat", 500, 0.2), _market("Republican", 800, 0.8)]}
    matches = pm.match_markets_to_candidates(event, candidates)
    by_name = {c.name: prob for c, _title, prob, _vol, _market in matches}
    assert by_name == {"Doug Jones": 0.2, "Tommy Tuberville": 0.8}


def test_two_candidates_sharing_a_last_name_disambiguated_by_first_name():
    """Real, confirmed case (2026-06-29): Alaska's Senate general has both
    the real incumbent, Dan S. Sullivan, and a different real candidate,
    Daniel J. Sullivan Jr., who filed specifically to run against him under
    a confusingly similar name (Alaska Supreme Court upheld his ballot
    placement). A bare last-name lookup would let whichever candidate is
    built into the dict last silently steal the other's market -- this
    poll matched Polymarket's real "Sen. Dan Sullivan" market to the decoy
    before the fix. First-name token overlap must resolve it correctly.
    """
    candidates = [
        FakeCandidate(1, "Mary Peltola", "DEM"),
        FakeCandidate(2, "Dan S. Sullivan", "REP"),
        FakeCandidate(3, "Daniel J. Sullivan Jr.", "REP"),
        FakeCandidate(4, "David Leslie", "DEM"),
    ]
    event = {
        "markets": [
            _market("Mary Peltola", 1000, 0.55),
            _market("Sen. Dan Sullivan", 900, 0.44),
            _market("David Leslie", 5, 0.01),
        ]
    }
    matches = pm.match_markets_to_candidates(event, candidates)
    by_name = {c.name: prob for c, _title, prob, _vol, _market in matches}
    assert by_name["Dan S. Sullivan"] == 0.44
    assert "Daniel J. Sullivan Jr." not in by_name


def test_genuinely_ambiguous_same_last_name_is_left_unmatched():
    """Two candidates sharing a last name where the market title carries no
    other distinguishing word at all can't be resolved -- must not guess."""
    candidates = [FakeCandidate(1, "Dan S. Sullivan", "REP"), FakeCandidate(2, "Daniel J. Sullivan Jr.", "REP")]
    event = {"markets": [_market("Sullivan", 900, 0.44)]}
    matches = pm.match_markets_to_candidates(event, candidates)
    assert matches == []


def test_combo_title_rejected():
    candidates = [FakeCandidate(1, "Toby Doeden", "REP"), FakeCandidate(2, "Larry Rhoden", "REP")]
    event = {"markets": [_market("Toby Doeden x Larry Rhoden", 900, 0.5)]}
    matches = pm.match_markets_to_candidates(event, candidates)
    assert matches == []


def test_zero_volume_market_excluded():
    candidates = [FakeCandidate(1, "Mike Collins", "REP")]
    event = {"markets": [_market("Mike Collins (R)", 0, 0.44)]}
    matches = pm.match_markets_to_candidates(event, candidates)
    assert matches == []
