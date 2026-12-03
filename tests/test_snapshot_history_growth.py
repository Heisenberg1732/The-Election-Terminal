"""A count watched by two sources must not keep re-inserting unchanged figures, and an official source still takes the display back from a news feed."""
from types import SimpleNamespace

from app.services import live_updater


def row(votes, source, *, final=False, pct=1.0, basis="unknown"):
    return SimpleNamespace(votes=votes, vote_pct=None, pct_reporting=pct, is_final=final, reporting_basis=basis, source_provider=source)


def test_unchanged_figures_from_a_second_source_are_not_written_again():
    official, feed = "ConnecticutResultsProvider", "nbc_general:CT"
    assert live_updater._adds_nothing(row(32, official), row(32, feed), feed, True)              # the same numbers under another name
    assert live_updater._adds_nothing(row(32, official), row(31, feed), feed, True)              # a feed repeating its own different number
    assert live_updater._adds_nothing(row(32, official, final=True), row(31, feed), feed, True)  # it could never be shown
    assert not live_updater._adds_nothing(row(31, feed), row(32, official), official, True)      # the official source takes the display back
    assert not live_updater._adds_nothing(row(32, official), row(31, feed), feed, False)         # a figure not sent before is news
    assert not live_updater._adds_nothing(row(32, official, pct=0.5), row(31, feed), feed, True)  # more complete than what is shown
