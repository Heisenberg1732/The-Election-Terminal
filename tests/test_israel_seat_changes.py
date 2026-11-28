"""Source signs and missing final-seat comparisons, with no network calls."""
import pytest

from app.services.israel_client import _parse_seat_change, parse_election_results
from ingestion.build_israel_election_results import add_party_seat_changes


@pytest.mark.parametrize('value,expected', [('\u22126', -6), ('\u20136', -6), ('-6', -6), ('+7', 7), ('0', 0), ('New', None), ('', None)])
def test_source_seat_change_signs(value, expected):
    assert _parse_seat_change(value) == expected


def test_actual_results_template_preserves_a_unicode_loss():
    rows = parse_election_results('{{Election results|party1=Example|votes1=100|seats1=26|sc1=\u22126}}')
    assert rows[0].seat_change == -6


def test_missing_deltas_use_known_baselines_without_overwriting_source_comparisons():
    data = {'parties': [
        {'seats': 26, 'lastElectionSeats': 32, 'seatChange': None},
        {'seats': 7, 'lastElectionSeats': 7, 'seatChange': 1},
        {'seats': 7, 'lastElectionSeats': 7},
        {'seats': 4, 'lastElectionSeats': 0},
        {'seats': 21, 'lastElectionSeats': None},
        {'seats': None, 'lastElectionSeats': 32},
    ]}
    add_party_seat_changes(data)
    assert [p.get('seatChange') for p in data['parties']] == [-6, 1, 0, 4, None, None]
