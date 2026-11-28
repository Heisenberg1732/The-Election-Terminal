"""The decision-desk projection: remaining vote estimated per unit, predicted from the unit's own split pooled with its region's, called at 99.5% (app/services/vote_projection.py)."""
import pytest

from app.services import vote_projection as vp
from app.services.vote_projection import ProjectionUnit as U


def _totals(units):
    out = {}
    for u in units:
        for k, v in u.counted.items():
            out[k] = out.get(k, 0) + v
    return out


def test_a_lead_the_arithmetic_cannot_clinch_is_still_called_when_the_remaining_vote_favours_the_leader():
    # a is ahead by 200k; 400k votes are still to come -- more than the lead, so the worst-case arithmetic cannot call it -- but they sit in a region a wins 3-to-1
    units = [
        U("n1", "north", {"a": 600_000, "b": 500_000}, 100, 100),
        U("south", "south", {"a": 450_000, "b": 350_000}, 100, 100),
        U("city", "city", {"a": 100_000, "b": 15_000}, 20, 100),       # 20% in; 80% (~460k votes) still to count, and it votes overwhelmingly a
    ]
    result = vp.project(units, _totals(units))
    assert result.leader == "a" and result.win_probability >= vp.CALL_PROBABILITY
    assert vp.decide(result)["state"] == "PROJECTED"


def test_the_same_lead_is_not_called_when_the_remaining_vote_lives_in_the_trailers_region():
    units = [
        U("n1", "north", {"a": 600_000, "b": 500_000}, 100, 100),
        U("south", "south", {"a": 450_000, "b": 350_000}, 100, 100),
        U("rural", "rural", {"a": 40_000, "b": 70_000}, 20, 100),      # still 80% out, and it votes clearly b
    ]
    result = vp.project(units, _totals(units))
    assert result.win_probability < vp.CALL_PROBABILITY
    assert vp.decide(result)["state"] == "UNCALLED"


def test_a_unit_with_nothing_counted_is_valued_from_its_region_not_the_nation():
    units = [
        U("done", "east", {"a": 90_000, "b": 10_000}, 10, 10),
        U("empty", "east", {}, 0, 10),
        U("other", "west", {"a": 40_000, "b": 60_000}, 10, 10),
    ]
    result = vp.project(units, _totals(units))
    assert result.remaining_estimate == 100_000                       # the empty unit takes the east's 10,000-per-station size
    assert result.margin_mean == pytest.approx(60_000 + 100_000 * 0.8)   # counted +60k, and the empty unit votes like the east (+80 points), not like the nation (+30)


def test_vote_the_model_cannot_ground_is_assumed_to_go_against_the_leader():
    units = [U("x", "r", {"a": 600_000, "b": 400_000}, 100, 100)]
    clean = vp.project(units, _totals(units))
    padded = vp.project(units, _totals(units), unmodelled_max=150_000)
    assert padded.margin_mean == pytest.approx(clean.margin_mean - 150_000)
    assert padded.unmodelled_max == 150_000


def test_a_majority_target_asks_for_more_than_half_of_every_valid_vote():
    units = [U("x", "r", {"a": 600_000, "b": 250_000, "c": 150_000}, 90, 100)]
    assert vp.project(units, _totals(units), target="majority").win_probability > 0.99
    split = [U("x", "r", {"a": 440_000, "b": 300_000, "c": 260_000}, 90, 100)]
    assert vp.project(split, _totals(split), target="majority").win_probability < 0.5


def test_nothing_to_model_gives_no_projection():
    assert vp.project([], {"a": 1, "b": 1}) is None
    assert vp.project([U("x", "r", {"a": 5}, 1, 1)], {"a": 5}) is None
    assert vp.decide(None) is None


def test_a_call_is_held_back_while_the_count_is_too_early():
    units = [U("x", "r", {"a": 900_000, "b": 100_000}, 99, 100)]
    result = vp.project(units, _totals(units))
    assert vp.decide(result, too_early=True)["state"] == "UNCALLED"


def test_a_standing_call_survives_a_wobble_but_is_withdrawn_when_the_model_loses_it():
    record = {"state": "PROJECTED", "candidate": "a"}
    wobble = vp.Projection("a", "plurality", 10_000, 5_000, 0.97, 100_000, 0)
    assert vp.decide(wobble, previous=record)["state"] == "PROJECTED"        # 97%: below the call line, above the keep line
    assert vp.decide(wobble)["state"] == "UNCALLED"                          # a fresh call needs the full 99.5%
    lost = vp.Projection("a", "plurality", 1_000, 5_000, 0.58, 100_000, 0)
    out = vp.decide(lost, previous=record)
    assert out["state"] == "UNCALLED" and out["retracted"] == "a"


def test_every_rival_counts_not_just_the_runner_up():
    units = [U("x", "r", {"a": 400_000, "b": 395_000, "c": 390_000}, 50, 100)]
    result = vp.project(units, _totals(units))
    assert result.win_probability < 0.5
