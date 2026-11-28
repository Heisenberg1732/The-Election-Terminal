import json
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
