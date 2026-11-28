"""Israel CEC client strictness and updater schedule. Synthetic records only (the live CEC host is unverified from this network, so nothing here claims live behaviour)."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services import israel_cec_client as cec
from app.services.israel_updater import FINAL_INTERVAL, LIVE_INTERVAL, UPCOMING_INTERVAL, next_interval


def _rec(name="A", code=1, eligible=100, cast=80, bad=2, valid=78, **lists):
    return {cec.COL_LOCALITY_NAME: name, cec.COL_LOCALITY_CODE: code, cec.COL_ELIGIBLE_VOTERS: eligible, cec.COL_VOTES_CAST: cast,
            cec.COL_DISQUALIFIED: bad, cec.COL_VALID_VOTES: valid, **lists}


def test_valid_records_parse_and_blank_list_cells_are_zero():
    out = cec._parse_locality_records([_rec(**{"מחל": "50", "שס": 28, "ג": None})])
    assert out[0].votes_by_letters == {"מחל": 50, "שס": 28}


def test_garbled_required_number_is_a_schema_error_not_zero():
    with pytest.raises(cec.CecSchemaError):
        cec._parse_locality_records([_rec(valid="n/a")])
    with pytest.raises(cec.CecSchemaError):
        cec._parse_locality_records([{cec.COL_LOCALITY_NAME: "A"}])


def test_impossible_counts_and_duplicates_are_rejected():
    with pytest.raises(cec.CecSchemaError):
        cec._parse_locality_records([_rec(cast=150)])
    with pytest.raises(cec.CecSchemaError):
        cec._parse_locality_records([_rec(), _rec()])


def test_unknown_list_votes_stay_in_totals():
    locs = cec._parse_locality_records([_rec(**{"מחל": 50, "זזז": 28})])
    summary = cec.summarize_national(locs, {"מחל": "Likud"}, 26)
    assert summary.votes_by_letters["זזז"] == 28 and summary.unresolved_votes == 28 and summary.votes_by_party_name == {"Likud": 50}


def test_updater_schedule_uses_jerusalem_day_and_backs_off():
    before = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    assert next_interval(before, False) == UPCOMING_INTERVAL
    # 22:30 UTC on the 26th is already election day (the 27th) in Jerusalem.
    assert next_interval(datetime(2026, 10, 26, 22, 30, tzinfo=timezone.utc), False) == LIVE_INTERVAL
    assert next_interval(datetime(2026, 11, 20, tzinfo=timezone.utc), True) == FINAL_INTERVAL
    assert next_interval(before, False, failures=3) == timedelta(minutes=4)
    assert next_interval(before, False, failures=10) == timedelta(minutes=15)
