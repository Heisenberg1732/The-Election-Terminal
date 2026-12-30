from datetime import datetime, timedelta

from app.services import us_call_model as m


def county(a, b, share):
    return ({1: a, 2: b}, share)


def assess(share, a=60000, b=40000):
    return m.assess({"x": county(a, b, share)}, {1: a, 2: b}, share)


def test_a_wide_lead_late_is_called_and_a_close_or_early_one_is_not():
    assert m.called(assess(0.9)) == 1
    assert m.called(assess(0.2)) is None                                   # under the minimum share of the vote
    assert m.called(assess(0.6, 50500, 49500)) is None
    assert assess(0.9)["remaining"] > 10000


def test_votes_that_cannot_be_placed_count_against_the_leader():
    counties = {"x": county(6000, 4000, 1.0)}
    assert m.called(m.assess(counties, {1: 6000, 2: 4000}, None, remaining={"x": 0.0})) == 1
    held_back = m.assess(counties, {1: 6000, 2: 4000}, None, remaining={"x": 0.0, "unreported": 9000.0})
    assert m.called(held_back) is None
    predicted = m.assess(counties, {1: 6000, 2: 4000}, None, remaining={"x": 0.0, "unreported": 9000.0}, expected={"unreported": {1: 0.8, 2: 0.2}})
    assert m.called(predicted) == 1


def test_a_call_must_hold_and_a_jumping_count_resets_it():
    start = datetime(2026, 11, 3, 20)
    sure, later = assess(0.9), assess(0.9, 61000, 40500)
    assert m.confirmed([(start, sure), (start + timedelta(minutes=2), later)]) is None
    assert m.confirmed([(start, sure), (start + timedelta(minutes=6), later)]) == (start + timedelta(minutes=6), 1)
    bad = assess(0.99, 180000, 120000)                                       # the count triples in one update
    assert m.confirmed([(start, sure), (start + timedelta(minutes=6), bad)]) is None
