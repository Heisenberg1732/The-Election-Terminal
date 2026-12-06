from app.services import kalshi_service as pm


class FakeCandidate:
    def __init__(self, id, name, party):
        self.id = id
        self.name = name
        self.party = party


def _market(title, volume, yes_price, **extra):
    return {
        "ticker": "T-" + title.replace(" ", ""),
        "yes_sub_title": title,
        "volume_fp": str(volume),
        "status": "active",
        "yes_bid_dollars": str(yes_price),
        "yes_ask_dollars": str(yes_price),
        "last_price_dollars": str(yes_price),
        **extra,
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
    poll matched Kalshi's real "Sen. Dan Sullivan" market to the decoy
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


def test_settled_market_shows_its_result_not_its_last_price():
    candidates = [FakeCandidate(1, "Xavier Becerra", "DEM"), FakeCandidate(2, "Steve Hilton", "REP")]
    event = {"markets": [
        _market("Xavier Becerra", 9000, 0.994, status="finalized", result="yes", yes_bid_dollars="0.0000"),
        _market("Steve Hilton", 9000, 0.003, status="finalized", result="no", yes_bid_dollars="0.0000"),
    ]}
    by_name = {c.name: prob for c, _t, prob, _v, _m in pm.match_markets_to_candidates(event, candidates)}
    assert by_name == {"Xavier Becerra": 1.0, "Steve Hilton": 0.0}


def test_open_market_uses_middle_of_a_tight_spread_and_last_trade_for_a_wide_one():
    assert pm.market_probability({"status": "active", "yes_bid_dollars": "0.40", "yes_ask_dollars": "0.44", "last_price_dollars": "0.30"}) == 0.42
    assert pm.market_probability({"status": "active", "yes_bid_dollars": "0.00", "yes_ask_dollars": "0.60", "last_price_dollars": "0.30"}) == 0.30
    assert pm.market_probability({"status": "active", "yes_bid_dollars": "0.00", "yes_ask_dollars": "0.00", "last_price_dollars": "0.0000"}) is None


def test_candle_price_prefers_the_days_trade_then_previous_then_middle():
    assert pm._candle_price({"price": {"close_dollars": "0.51"}}) == 0.51
    assert pm._candle_price({"price": {"previous_dollars": "0.30"}}) == 0.30
    assert pm._candle_price({"price": {}, "yes_bid": {"close_dollars": "0.40"}, "yes_ask": {"close_dollars": "0.44"}}) == 0.42
    assert pm._candle_price({"price": {}}) is None


def test_candle_price_reads_historical_spelling():
    assert pm._candle_price({"price": {"close": None, "previous": "0.0500"}}) == 0.05
    assert pm._candle_price({"price": {"close": "0.2"}}) == 0.2


def test_a_different_first_name_with_the_same_surname_is_not_the_candidate():
    candidates = [FakeCandidate(1, "Darline Graham", "REP")]
    assert pm.match_markets_to_candidates({"markets": [_market("Lindsey Graham", 900, 0.9)]}, candidates) == []
    assert len(pm.match_markets_to_candidates({"markets": [_market("Sen. Darline Graham", 900, 0.9)]}, candidates)) == 1


def test_party_tag_on_the_candidate_name_does_not_hide_the_surname():
    candidates = [FakeCandidate(1, "John F. Reed (DEM)", "DEM")]
    assert len(pm.match_markets_to_candidates({"markets": [_market("Jack Reed", 900, 0.99)]}, candidates)) == 1
