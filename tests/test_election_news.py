from datetime import date, datetime, timedelta, timezone
import json

import pytest
import requests

from app.services import election_news as news
from app.services import ticker_service
from app.services.news_sources import ALIASES, SOURCES

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
BBC = next(s for s in SOURCES if s.publisher == 'BBC')
BBC_US = next(s for s in SOURCES if s.url.endswith('us_and_canada/rss.xml'))


def feed(title='Germany coalition talks continue', date='Wed, 02 Dec 2026 10:00:00 GMT', link='https://www.bbc.com/news/example', summary=''):
    return (f'<rss><channel><item><title>{title}</title><link>{link}</link><description>{summary}</description>'
            f'<pubDate>{date}</pubDate></item></channel></rss>').encode()


def local(country):
    return next(s for s in SOURCES if s.kind == 'local' and s.countries == (country,))


@pytest.fixture(autouse=True)
def no_real_files(tmp_path, monkeypatch):
    monkeypatch.setattr(news, 'CACHE', tmp_path / 'news.json')
    monkeypatch.setattr(news, 'RETIRED', tmp_path / 'retired.json')
    monkeypatch.setattr(news, 'election_dates', lambda: {})


def test_publication_date_controls_expiry_and_future_stories_are_excluded():
    assert news.fresh('Coalition talks', NOW - timedelta(days=6), NOW)
    assert not news.fresh('Coalition talks', NOW - timedelta(days=8), NOW)
    assert not news.fresh('Election results', NOW - timedelta(hours=49), NOW)
    assert not news.fresh('Election results', NOW + timedelta(minutes=1), NOW)
    assert news.usable('Coalition talks', NOW - timedelta(days=29), NOW)
    assert not news.usable('Coalition talks', NOW - timedelta(days=31), NOW)
    assert not news.usable('Election results', NOW - timedelta(days=3), NOW)         # an old count is never brought back


def test_feed_needs_country_politics_real_date_and_publisher_link():
    rows = news.parse_feed(feed(), BBC, {'Germany', 'Spain'}, NOW)
    assert [r['country'] for r in rows] == ['Germany']
    assert rows[0]['publishedAt'].startswith('2026-12-02T10:00')
    for body in [feed(title='Germany football match'), feed(date=''), feed(link='https://unreviewed.example/article'), feed(date='Sun, 25 Oct 2026 10:00:00 GMT')]:
        assert news.parse_feed(body, BBC, {'Germany'}, NOW) == []
    with pytest.raises(ValueError):
        news.parse_feed(b'<!DOCTYPE rss><rss/>', BBC, {'Germany'}, NOW)


def test_stories_go_only_to_the_country_they_are_about():
    assert news.countries_for(BBC_US, 'US Senate passes budget', '') == ['United States']
    assert news.countries_for(BBC_US, 'Schumer will not run as Democrats regroup', '') == ['United States']
    assert news.countries_for(BBC_US, 'Carney bill passes parliament', '') == []
    assert news.countries_for(BBC, 'Qatar praises Trump government', '') == []
    assert news.countries_for(BBC_US, 'US military says jet was shot down', '') == []              # not U.S. domestic politics
    assert news.countries_for(local('Switzerland'), 'How easy is it to pay with a 1,000-franc bill?', '') == []
    assert news.countries_for(local('Latvia'), 'El Congreso aprueba el presupuesto de Latvia', '') == []              # not in English
    assert news.countries_for(BBC, 'Minister tells us to wait', '') == []                 # "us" is not the US
    assert news.countries_for(BBC, 'New Mexico governor signs bill', '') == []
    latvia = local('Latvia')
    assert news.countries_for(latvia, 'Saeima approves budget', '') == ['Latvia']
    assert news.countries_for(latvia, 'China parliament meets', '') == []                  # foreign news in a local outlet
    assert news.countries_for(latvia, 'China envoy visits parliament', 'He was received in Riga.') == []         # led by another country's affairs
    assert news.countries_for(latvia, 'Saeima to consider tougher sanctions on Russia', '') == ['Latvia']
    assert news.countries_for(latvia, 'Basketball federation elects president', '') == []
    sweden = next(s for s in SOURCES if s.kind == 'tag' and s.countries == ('Sweden',))
    assert news.countries_for(sweden, 'Activist expelled by court', 'A hearing in Lyon.') == []
    assert news.countries_for(sweden, 'Government falls', 'Sweden faces new talks.') == ['Sweden']


def test_the_us_ticker_leaves_out_opinion_polls_but_not_voting_news():
    for text in ('New poll shows tight Senate race', 'Pollster sees swing', 'Early polling favours governor'):
        assert ticker_service._POLL_STORY.search(text), text
    for text in ('Voters head to the polls in Louisiana', 'Polls close at 8 p.m.', 'Judge keeps polling places open', 'Pollution bill passes House'):
        assert not ticker_service._POLL_STORY.search(text), text


def test_every_country_with_a_ticker_has_its_own_source_and_words():
    countries = set(ticker_service.COUNTRY_SCOPE_NAMES.values()) | {'United States'}
    covered = {c for s in SOURCES for c in s.countries}
    assert countries <= covered, sorted(countries - covered)
    assert countries <= set(ALIASES), sorted(countries - set(ALIASES))
    assert all(s.url.startswith('https://') and s.kind in ('world', 'tag', 'local') for s in SOURCES)


def test_refresh_keeps_good_sources_during_outage_but_never_renews_old_news():
    def fetch(source):
        if source.publisher != 'BBC':
            raise requests.Timeout('fixture')
        return feed()
    assert news.refresh(NOW, fetcher=fetch) == 1
    def outage(source):
        raise requests.Timeout('fixture')
    assert news.refresh(NOW + timedelta(hours=1), fetcher=outage) == 1
    stored = json.loads(news.CACHE.read_text())
    assert stored['items'][0]['publishedAt'] == '2026-12-02T10:00:00+00:00'
    news.RETIRED.write_text(json.dumps({'urls': [stored['items'][0]['url']]}))
    assert news.read_rows(NOW) == []
    assert news.refresh(NOW + timedelta(days=31), fetcher=outage) == 0


def test_a_story_that_drops_off_its_feed_stays_until_it_expires():
    only_bbc = lambda body: (lambda source: body if source == BBC else b'<rss/>')
    assert news.refresh(NOW, fetcher=only_bbc(feed())) == 1
    later = feed(title='Germany budget vote', link='https://www.bbc.com/news/other')
    assert news.refresh(NOW + timedelta(hours=1), fetcher=only_bbc(later)) == 2


def _db(rows):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app.models.election import Headline

    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    for i, (text, published) in enumerate(rows):
        db.add(Headline(headline=text, published_at=published, source_name=f's{i}', source_url=f'https://x/{i}', country='Latvia'))
    db.commit()
    return db


def test_a_thin_country_is_topped_up_with_dated_older_stories_and_a_busy_one_is_not():
    thin = _db([('Cabinet agrees budget', date(2026, 12, 1)), ('Mayor steps down', date(2026, 11, 12)), ('Long gone', date(2026, 9, 1))])
    texts = [i['text'] for i in ticker_service.build_country_ticker_items(thin, NOW, 'latvia')]
    assert texts == ['Cabinet agrees budget', 'Nov 12 · Mayor steps down']
    busy = _db([('Cabinet agrees budget', date(2026, 12, 1)), ('Opposition files motion', date(2026, 11, 30)),
                ('Court rules on pensions', date(2026, 11, 29)), ('Mayor steps down', date(2026, 11, 12))])
    assert 'Mayor' not in ' '.join(i['text'] for i in ticker_service.build_country_ticker_items(busy, NOW, 'latvia'))


def test_stories_from_before_an_election_are_dropped_once_it_is_held(monkeypatch):
    monkeypatch.setattr(news, 'election_dates', lambda: {'Latvia': {date(2026, 11, 28)}})
    db = _db([('Voters weigh the parties', date(2026, 11, 27)), ('President invites winner to form cabinet', date(2026, 11, 30))])
    assert [i['text'] for i in ticker_service.build_country_ticker_items(db, NOW, 'latvia')] == ['President invites winner to form cabinet']


def test_a_headline_led_by_another_countrys_affairs_is_not_this_countrys_news():
    about = news.about
    assert not about('Zelenskyy urges pressure on Russia after Trump threatens funding cut', 'Russia')
    assert not about('UK to provide more Storm Shadow missiles to Ukraine', 'Russia')
    assert not about('Seven-day countdown for Israel’s parliament to vote on Eisenkot government', 'United States')
    assert not about('Venezuela opposition figure returns from exile', 'Spain')
    assert not about('India wants to be a chip powerhouse', 'Taiwan')
    assert not about('Eisenkot seeking to broaden support for minority government', 'Taiwan')
    assert not about('Trump threatens troops and Ukraine aid cuts if government shuts down', 'Japan')
    assert not about('Number of youth mobility scheme places in UK for each EU country revealed', 'Bulgaria')
    assert not about('Moscow Protests Japan’s Plan to Deploy Hypersonic Missiles', 'Japan')


def test_a_headline_about_this_country_stays_even_when_others_are_named():
    about = news.about
    assert about('Hungary names Russia as aggressor in Ukraine war', 'Hungary')              # led by Hungary
    assert about('Latvia and Canada to team up on military sports infrastructure', 'Canada')  # joined
    assert about('Nepal, Japan discuss cooperation to improve public education', 'Japan')
    assert about('Chinese automotive supplier cancels deal in Hungary', 'Hungary')            # where it happens
    assert about('Ukraine: Zelenskyy to meet with UK’s Andy Burnham in London', 'United Kingdom')
    assert about('Parliament passes the budget', 'Estonia')                                   # names no place: the outlet decides
    assert about('Taiwan’s Thailand envoy named vice foreign minister', 'Taiwan')
    assert not about('Taiwan’s Thailand envoy named vice foreign minister', 'Thailand')
    assert about('South Sudan candidate wants to pay nomination fee in cows', 'South Sudan')  # not "Sudan"
    assert about('Trump aide emailed Fed officials', 'United States')


def test_stories_stored_before_the_rule_are_checked_when_read(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    items = [{'country': 'Spain', 'title': 'Venezuela opposition figure returns from exile', 'url': 'https://x.test/1', 'publisher': 'P',
              'publishedAt': now.isoformat(), 'feed': 'f'},
             {'country': 'Spain', 'title': 'Spanish government passes budget', 'url': 'https://x.test/2', 'publisher': 'P',
              'publishedAt': now.isoformat(), 'feed': 'f'}]
    cache = tmp_path / 'news.json'
    cache.write_text(json.dumps({'items': items}), encoding='utf-8')
    monkeypatch.setattr(news, 'CACHE', cache)
    monkeypatch.setattr(news, '_cache_read', {'key': None, 'rows': []})
    monkeypatch.setattr(news, 'retired_urls', lambda: set())
    assert [row.headline for row in news.read_rows(now)] == ['Spanish government passes budget']


def test_only_english_headlines_are_shown():
    from app.services.election_news import is_english

    assert is_english("Seven-day countdown for Israel's parliament to vote on Eisenkot government")
    assert is_english("Eisenkot, Netanyahu, Lapid")                                    # names only
    assert not is_english("Guatemala refuerza su blindaje financiero ante el lavado de dinero")
    assert not is_english("El Govern defensa els protocols d’Afers Socials")
    assert not is_english("Le Burundi à Lagos")
    assert not is_english("Президент подписал закон")
    assert not any(source.language != "en" for source in SOURCES)                      # no feed in another language is read

