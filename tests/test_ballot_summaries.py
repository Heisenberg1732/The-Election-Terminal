import json
from datetime import date
from pathlib import Path

from app.services import ballot_summaries

FILE = Path(ballot_summaries.SUMMARIES_PATH)


def test_every_summary_has_all_three_parts_and_is_plain_text():
    data = json.loads(FILE.read_text(encoding='utf-8'))
    assert len(data) > 100
    for key, entry in data.items():
        assert '|' in key, key
        for part in ('about', 'yes', 'no'):
            assert isinstance(entry.get(part), str) and entry[part].strip(), (key, part)
            assert '<' not in entry[part], (key, part)


def test_summary_lookup_returns_the_three_parts_or_nothing():
    got = ballot_summaries.summary_for('GA', 'Amendment 1')
    assert got and set(got) == {'about', 'yes', 'no'} and '4,000' in got['yes']
    assert ballot_summaries.summary_for('GA', 'Amendment 99') is None
    assert ballot_summaries.summary_for(None, 'Amendment 1') is None


def test_a_number_used_twice_shows_each_vote_its_own_summary():
    may = ballot_summaries.summary_for('LA', 'Amendment 1', date(2026, 5, 16))
    november = ballot_summaries.summary_for('LA', 'Amendment 1', date(2026, 11, 3))
    assert 'civil service' in may['yes'] and 'veteran' in november['yes']
    # Never one election's wording for another's.
    assert ballot_summaries.summary_for('LA', 'Amendment 1') is None
    assert ballot_summaries.summary_for('LA', 'Amendment 1', date(2026, 10, 10)) is None


def test_an_ordinary_measure_is_found_whatever_date_is_asked():
    assert ballot_summaries.summary_for('GA', 'Amendment 1', date(2026, 11, 3))
