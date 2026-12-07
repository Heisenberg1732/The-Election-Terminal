"""One headline per story, and today's ticker on every year's map. Headlines are real ones seen on the ticker on 2026-12-06."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import election_news, story_grouping, ticker_service

NOW = datetime(2026, 12, 7, 6, tzinfo=timezone.utc)


def rows(country, *headlines):
    """Newest first, an hour apart."""
    return [SimpleNamespace(id=i, headline=text, country=country, source_url=f"https://x/{country}/{i}", source_name="t",
                            moment=NOW - timedelta(hours=i), published_at=(NOW - timedelta(hours=i)).date())
            for i, text in enumerate(headlines)]


def told(country, *headlines):
    return [row.headline for row in story_grouping.one_per_story(rows(country, *headlines))]


def test_one_government_being_formed_is_one_story():
    shown = told(
        "Israel",
        "Eisenkot says he's ready to form Israeli government",
        "Eisenkot announces new government in Israel",
        "What hurdles remain for Eisenkot to become Israel's next PM?",
        "Israel’s Eisenkot announces he can form government and oust Netanyahu",
        "Israel says killed Hamas military commander in Gaza",
        "Race to form new Israeli governing coalition hit by ultimatum",
        "Eisenkot nears deal to replace Netanyahu as Bennett's coalition bid backfires",
        "Israeli military kills chief of Hamas' armed wing in Gaza strike",
    )
    assert len(shown) == 2
    assert "Eisenkot" in shown[0] and "?" not in shown[0] and "Hamas" in shown[1]


def test_one_retirement_and_one_win_are_each_one_story():
    assert len(told("United States",
                    "Senator Schumer announces plans to retire",
                    "Democratic Senate leader Chuck Schumer will not seek re-election in 2028",
                    "Chuck Schumer to retire in 2028 after bid to oust him as Senate Democratic leader")) == 1
    shown = told("The Gambia",
                 "Adama Barrow Declared Winner of The Gambia’s 2026 Presidential Election, Securing Third Term",
                 "The Gambia’s incumbent Barrow re-elected for third presidential term",
                 "Gambian president wins third term in tight election",
                 "Gambian President Adama Barrow seeks controversial third term")
    assert len(shown) == 1 and "seeks" not in shown[0]                       # what has happened speaks for the story


def test_different_stories_stay_apart():
    separate = {
        "United States": ["Ex-Trump adviser John Bolton jailed for mishandling classified material",
                          "Trump renames 2 California landmarks in honor of John Wayne after airport name change"],
        "France": ["France's Le Pen meets Meloni with eye on new European alliances",
                   "Marine Le Pen calls for AI labelling rules, which the EU already has",
                   "French parliament approves wider compensation for nuclear test victims"],
        "Argentina": ["Milei government scores legislative wins, despite economic uncertainty",
                      "Lula won’t invite Milei to inauguration after foreign minister’s remarks"],
        "Russia": ["Germany Summons Russian Ambassador After ‘Provocative’ Attack Near Embassy in Kyiv",
                   "Moscow Summons Albanian and Libyan Ambassadors Over Ukrainian Attack on Warship in Benghazi"],
    }
    for country, headlines in separate.items():
        assert told(country, *headlines) == headlines, country


def test_no_headline_is_rewritten_and_current_reports_are_preferred():
    pool = rows("Mongolia", "Why President Khurelsukh Resigned and What Happens Next",
                "Mongolia President Khurelsukh Resigns Over Tavan Tolgoi Railway Kickback Claim")
    assert story_grouping.one_per_story(pool) == [pool[1]]                   # the statement, not the explainer
    assert story_grouping.one_per_story(pool, preferred=lambda row: row is pool[0]) == [pool[0]]


@pytest.fixture
def stories(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.db import Base
    from app.models.election import Headline

    monkeypatch.setattr(election_news, "CACHE", tmp_path / "news.json")
    monkeypatch.setattr(election_news, "RETIRED", tmp_path / "retired.json")
    monkeypatch.setattr(election_news, "election_dates", lambda: {})
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        for i, (text, country) in enumerate([("Eisenkot announces new government in Israel", "Israel"),
                                             ("Eisenkot says he's ready to form Israeli government", "Israel"),
                                             ("Senator Schumer announces plans to retire", "United States")]):
            db.add(Headline(headline=text, published_at=date.today(), source_name="t", source_url=f"https://x/{i}", country=country))
        db.commit()
    return Session


def test_every_ticker_tells_a_story_once(stories):
    now = datetime.now(timezone.utc)
    with stories() as db:
        assert len(ticker_service.build_country_ticker_items(db, now, "israel")) == 1
        assert len(ticker_service.build_world_ticker_items(db, now)) == 2


def test_every_years_map_gets_todays_ticker(stories):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import routes_ticker
    from app.db import get_db

    def session_for_the_page_year(year):
        def override():
            with stories() as db:
                db.info["election_year"] = year
                yield db
        return override

    app = FastAPI()
    app.include_router(routes_ticker.router)
    answers = []
    for year in (2026, 2027, 2028):
        app.dependency_overrides[get_db] = session_for_the_page_year(year)
        client = TestClient(app)
        answers.append([item["text"] for item in client.get("/api/ticker?scope=us").json()["items"]])
    assert answers == [["Senator Schumer announces plans to retire"]] * 3
