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
    headlines = [{"id": "headline-1", "kind": "headline", "is_key": False, "interrupt": False, "text": "x"}]

    ordered = _order_items(results, polls_closed, election_today, headlines)

    assert [i["id"] for i in ordered] == [
        called_key["id"],
        live_key["id"],
        polls_closed[0]["id"],
        election_today[0]["id"],
        called_other["id"],
        live_other["id"],
        headlines[0]["id"],
    ]


def test_order_items_skips_empty_categories():
    called_key = _item("result_called", True)
    ordered = _order_items([called_key], [], [], [])
    assert ordered == [called_key]


def _world_db(rows):
    """In-memory SQLite session holding the given (headline, date, country) rows."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app.models.election import Headline

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    for i, (text, published, country) in enumerate(rows):
        db.add(Headline(headline=text, published_at=published, source_name="t", source_url=f"https://x/{i}", country=country))
    db.commit()
    return db


def test_world_ticker_spreads_across_countries_and_caps_us():
    from datetime import timezone

    from app.services import ticker_service

    now = datetime(2026, 10, 13, 12, 0, tzinfo=timezone.utc)
    rows = [(f"US story {i}", date(2026, 10, 12 - i % 3), "United States") for i in range(10)]
    rows += [("Sweden vote count", date(2026, 9, 20), "Sweden"), ("Brazil runoff set", date(2026, 10, 5), "Brazil")]
    items = ticker_service.build_world_ticker_items(_world_db(rows), now)
    texts = [i["text"] for i in items]
    assert sum(t.startswith("US story") for t in texts) == ticker_service.WORLD_US_HEADLINE_CAP
    assert any("Sweden" in t for t in texts) and any("Brazil" in t for t in texts)
    # the first round deals one story per country, so a US story can't take every early slot
    assert sum(t.startswith("US story") for t in texts[:3]) <= 1


def test_world_ticker_tags_foreign_headlines_without_their_country():
    from datetime import timezone

    from app.services import ticker_service

    now = datetime(2026, 10, 13, 12, 0, tzinfo=timezone.utc)
    rows = [("Would anyone like to be the prime minister?", date(2026, 10, 7), "New Zealand"),
            ("Sweden's talks end with no result", date(2026, 9, 28), "Sweden")]
    texts = [i["text"] for i in ticker_service.build_world_ticker_items(_world_db(rows), now)]
    assert "New Zealand: Would anyone like to be the prime minister?" in texts
    assert "Sweden's talks end with no result" in texts  # already names the country


def test_country_ticker_has_only_that_countrys_headlines():
    from datetime import timezone

    from app.services import ticker_service

    now = datetime(2026, 10, 13, 12, 0, tzinfo=timezone.utc)
    rows = [
        ("Sweden talks end", date(2026, 9, 28), "Sweden"),
        ("Older Sweden story", date(2026, 8, 1), "Sweden"),
        ("Brazil runoff set", date(2026, 10, 5), "Brazil"),
        ("US Senate poll", date(2026, 10, 10), "United States"),
        ("Ancient Sweden story", date(2025, 1, 1), "Sweden"),
    ]
    db = _world_db(rows)
    texts = [i["text"] for i in ticker_service.build_country_ticker_items(db, now, "sweden")]
    assert texts == ["Sweden talks end", "Older Sweden story"]  # newest first, in the window, no other country
    assert ticker_service.build_country_ticker_items(db, now, "atlantis") == []
