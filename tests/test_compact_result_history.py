"""Compacting the result history removes only repeats: every change, and the first and last time each figure was seen, stays."""
from ingestion.compact_result_history import repeats


def row(number, minute, votes, source="a", winner=None):
    return {"id": number, "timestamp": f"2026-11-04 00:{minute:02d}:00.000000", "county_fips": None, "candidate_id": 1, "round_number": None, "source_provider": source,
            "votes": votes, "vote_pct": 0.5, "pct_reporting": 0.5, "is_final": False, "winner": winner, "advanced": None, "reporting_basis": None}


def test_only_the_middle_of_an_unchanged_run_is_deleted():
    rows = [row(1, 0, 10), row(2, 1, 10), row(3, 2, 10), row(4, 3, 10), row(5, 4, 12), row(6, 5, 10), row(7, 6, 10)]
    assert repeats(rows) == [2, 3]
    assert repeats(reversed(rows)) == [2, 3]


def test_a_new_winner_mark_or_another_source_is_a_different_figure():
    rows = [row(1, 0, 10), row(2, 1, 10, winner=True), row(3, 2, 10, winner=True), row(4, 3, 10, source="b"), row(5, 4, 10, winner=True)]
    assert repeats(rows) == [3]                     # row 1 has no winner mark; 2, 3 and 5 are one run of source "a" (source "b" is its own series), so only its middle goes


def test_copies_of_one_moment_leave_one_row():
    assert repeats([row(1, 0, 10), row(2, 0, 10), row(3, 0, 10)]) == [1, 2]
