"""Votes remaining where early votes post before precincts (app/services/early_first_estimate.py). Synthetic counts only."""

from types import SimpleNamespace

from app.services import early_first_estimate as estimator

SHARES = {"A": 0.4}


def history(*postings):
    """One parish "A", two candidates: (minute, total votes, precinct share)."""
    rows = []
    for minute, total, share in postings:
        for candidate, votes in ((1, total // 2), (2, total - total // 2)):
            rows.append(SimpleNamespace(county_fips="A", candidate_id=candidate, votes=votes, pct_reporting=share, is_final=False, timestamp=minute))
    return estimator.parish_histories(rows)


def remaining(*postings):
    return estimator.estimate(history(*postings), {"A": 30_000}, SHARES, 0.4, None)["A"]


def test_early_vote_is_the_last_posting_before_any_precinct():
    assert history((1, 3_000, 0.0), (2, 4_000, 0.0), (3, 5_000, 0.1))["A"]["early"] == 4_000


def test_early_vote_posted_with_the_first_precincts():
    assert history((1, 4_000, 0.02), (2, 9_000, 0.5))["A"]["early"] == 4_000


def test_election_day_is_sized_from_the_early_share():
    assert remaining((1, 4_000, 0.0)) == 6_000                    # 4,000 early at a 40% share: 10,000 in all


def test_precincts_move_the_estimate_toward_what_they_show():
    # 4,000 early, then precincts running at twice the expected Election Day vote (12,000 rather than 6,000)
    at_10 = remaining((1, 4_000, 0.0), (2, 5_200, 0.1))
    at_40 = remaining((1, 4_000, 0.0), (2, 8_800, 0.4))
    at_60 = remaining((1, 4_000, 0.0), (2, 11_200, 0.6))
    assert round(at_10) == 5_400                                   # too few precincts to say: the early-based figure, less the share now in
    assert round(at_40) == 5_400 and at_40 > 6_000 * 0.6           # halfway: (6,000 + 12,000) / 2 x 0.6
    assert round(at_60) == 4_800                                   # the precincts' own figure: 12,000 x 0.4
    assert remaining((1, 4_000, 0.0), (2, 16_000, 1.0)) == 0


def test_a_parish_with_nothing_in_is_sized_at_the_others_rate():
    sizes = {"A": 30_000, "B": 15_000}
    by = estimator.estimate(history((1, 4_000, 0.0)), sizes, SHARES, 0.4, None)
    assert by["B"] == 5_000                                        # A is running at a third of its first round
    assert estimator.estimate({}, sizes, SHARES, 0.4, None) is None          # before any vote, without an entered early-vote count, nothing is shown
    assert estimator.estimate({}, sizes, SHARES, 0.4, 0.5)["B"] == 7_500


def test_district_totals_are_the_sum_of_parishes():
    by = {"A": 6_000.0, "B": 5_000.0}
    assert estimator.vote_estimate(by, 4_000, 0.0, False) == (11_000, 4_000 / 15_000)
    assert estimator.vote_estimate(by, 4_000, 0.0, False, "A") == (6_000, 0.4)
    assert estimator.vote_estimate(by, 4_000, 1.0, False) == (0, 1.0)
    assert estimator.vote_estimate(by, 4_000, 0.0, False, "C") is None
