"""Too Early / Too Close to Call: the shared rule, and how the U.S. race summary uses it."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services import call_characterization as cc
from app.services.call_characterization import TOO_CLOSE, TOO_EARLY, characterize

NOW = datetime(2026, 11, 3, 23, 0, tzinfo=timezone.utc)


def _c(**kw):
    base = dict(live=True, called=False, is_final=False, counted_votes=10_000, fraction_counted=0.7, batches=5, contenders=2)
    base.update(kw)
    return characterize(**base)


def test_plenty_of_data_and_no_call_is_too_close():
    assert _c().state == TOO_CLOSE


def test_too_little_counted_is_too_early():
    assert _c(fraction_counted=0.2).state == TOO_EARLY
    assert _c(fraction_counted=None).state == TOO_EARLY          # no figure from the source is not enough data


def test_too_few_batches_is_too_early_even_with_half_the_vote_in():
    assert _c(fraction_counted=0.6, batches=2).state == TOO_EARLY
    assert _c(fraction_counted=0.6, batches=3).state == TOO_CLOSE


def test_plentiful_vote_from_a_single_drop_is_too_close_not_too_early():
    assert _c(fraction_counted=0.95, batches=1).state == TOO_CLOSE


def test_unknown_batch_history_never_holds_a_race_at_too_early():
    assert _c(fraction_counted=0.6, batches=None).state == TOO_CLOSE


def test_nothing_is_labelled_when_not_live_called_final_empty_or_uncontested():
    assert _c(live=False) is None
    assert _c(called=True) is None
    assert _c(is_final=True) is None
    assert _c(counted_votes=0) is None
    assert _c(counted_votes=None) is None
    assert _c(contenders=1) is None


def test_results_are_live_window():
    assert cc.results_are_live(NOW - timedelta(hours=3), now=NOW)
    assert cc.results_are_live(NOW - timedelta(days=9), now=NOW)
    assert not cc.results_are_live(NOW - timedelta(days=60), now=NOW)
    assert not cc.results_are_live(None, now=NOW)
    assert cc.results_are_live((NOW - timedelta(hours=1)).replace(tzinfo=None), now=NOW)   # the database stores naive UTC


def test_distinct_batches_counts_moments_not_rows():
    t1, t2 = NOW, NOW + timedelta(minutes=5)
    assert cc.distinct_batches([t1, t1, t2, None]) == 2


# ---- a reporting figure the source does not really give must not hold a contest at "too early" ---------------------------------------------------------------------
def test_usable_fraction_trusts_a_real_reporting_figure():
    assert cc.usable_fraction(0.62, 500_000, 300_000, "precincts") == 0.62


@pytest.mark.parametrize("pct,basis", [(None, None), (0.0, None), (1.0, "counties_reporting"), (1.7, None)])
def test_usable_fraction_falls_back_to_the_expected_vote_when_the_figure_is_unusable(pct, basis):
    assert cc.usable_fraction(pct, 600_000, 400_000, basis) == pytest.approx(0.6)


def test_usable_fraction_is_none_without_any_basis_and_zero_before_votes():
    assert cc.usable_fraction(None, 600_000, None, None) is None
    assert cc.usable_fraction(0.0, 0, 400_000, None) == 0.0


def test_plenty_of_vote_with_no_reporting_figure_reads_too_close_not_too_early():
    fraction = cc.usable_fraction(0.0, 600_000, 400_000, None)               # the source says 0% reporting yet 600,000 votes are in
    result = cc.characterize(live=True, called=False, counted_votes=600_000, fraction_counted=fraction, batches=5, contenders=2)
    assert result.state == cc.TOO_CLOSE
    early = cc.characterize(live=True, called=False, counted_votes=5_000, fraction_counted=cc.usable_fraction(0.0, 5_000, 995_000, None), batches=1, contenders=2)
    assert early.state == cc.TOO_EARLY
