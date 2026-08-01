from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.services.ticker_service import _in_live_window, _order_items

EASTERN = ZoneInfo("America/New_York")
ELECTION_DATE = date(2026, 11, 3)


def _item(kind, is_key, suffix="a"):
    return {"id": f"{kind}-{is_key}-{suffix}", "kind": kind, "is_key": is_key, "interrupt": False, "text": "x"}


def test_in_live_window_true_on_election_day():
    assert _in_live_window(ELECTION_DATE, datetime(2026, 11, 3, 20, 0, tzinfo=EASTERN))


def test_in_live_window_true_before_6am_next_day():
    assert _in_live_window(ELECTION_DATE, datetime(2026, 11, 4, 5, 59, tzinfo=EASTERN))


def test_in_live_window_false_at_6am_next_day():
    assert not _in_live_window(ELECTION_DATE, datetime(2026, 11, 4, 6, 0, tzinfo=EASTERN))


def test_in_live_window_false_before_election_day():
    assert not _in_live_window(ELECTION_DATE, datetime(2026, 11, 3, 0, 0, 0, tzinfo=EASTERN) - datetime.resolution)


def test_order_items_priority():
    called_key = _item("result_called", True)
    live_key = _item("result_live", True)
    called_other = _item("result_called", False)
    live_other = _item("result_live", False)
    results = [live_other, called_other, live_key, called_key]  # deliberately shuffled

    polls_closed = [{"id": "polls-closed-1", "kind": "polls_closed", "is_key": False, "interrupt": False, "text": "x"}]
    election_today = [{"id": "election-today-1", "kind": "election_today", "is_key": False, "interrupt": False, "text": "x"}]
    key_polls = [{"id": "poll-1", "kind": "poll", "is_key": True, "interrupt": False, "text": "x"}]
    headlines = [{"id": "headline-1", "kind": "headline", "is_key": False, "interrupt": False, "text": "x"}]

    ordered = _order_items(results, polls_closed, election_today, key_polls, headlines)

    assert [i["id"] for i in ordered] == [
        called_key["id"],
        live_key["id"],
        polls_closed[0]["id"],
        election_today[0]["id"],
        called_other["id"],
        live_other["id"],
        key_polls[0]["id"],
        headlines[0]["id"],
    ]


def test_order_items_skips_empty_categories():
    called_key = _item("result_called", True)
    ordered = _order_items([called_key], [], [], [], [])
    assert ordered == [called_key]
