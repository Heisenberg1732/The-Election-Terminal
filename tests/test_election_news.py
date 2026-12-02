from datetime import datetime, timedelta, timezone
import json

import pytest
import requests

from app.services import election_news as news

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def feed(title='Germany coalition talks continue', date='Wed, 02 Dec 2026 10:00:00 GMT', link='https://www.bbc.com/news/example'):
    return f'<rss><channel><item><title>{title}</title><link>{link}</link><pubDate>{date}</pubDate></item></channel></rss>'.encode()


def test_publication_date_controls_expiry_and_future_stories_are_excluded():
    assert news.fresh('Coalition talks', NOW - timedelta(days=6), NOW)
    assert not news.fresh('Coalition talks', NOW - timedelta(days=8), NOW)
    assert not news.fresh('Election results', NOW - timedelta(hours=49), NOW)
    assert not news.fresh('Election results', NOW + timedelta(minutes=1), NOW)


def test_feed_needs_country_politics_real_date_and_publisher_link():
    rows = news.parse_feed(feed(), 'BBC', {'Germany', 'Spain'}, NOW)
    assert [r['country'] for r in rows] == ['Germany']
    assert rows[0]['publishedAt'].startswith('2026-12-02T10:00')
    for body in [feed(title='Germany football match'), feed(date=''), feed(link='https://unreviewed.example/article'), feed(date='Wed, 25 Nov 2026 10:00:00 GMT')]:
        assert news.parse_feed(body, 'BBC', {'Germany'}, NOW) == []
    with pytest.raises(ValueError):
        news.parse_feed(b'<!DOCTYPE rss><rss/>', 'BBC', {'Germany'}, NOW)


def test_refresh_keeps_good_sources_during_outage_but_never_renews_old_news(tmp_path, monkeypatch):
    monkeypatch.setattr(news, 'CACHE', tmp_path / 'news.json')
    monkeypatch.setattr(news, 'RETIRED', tmp_path / 'retired.json')
    def fetch(publisher):
        if publisher != 'BBC':
            raise requests.Timeout('fixture')
        return feed()
    assert news.refresh(NOW, fetcher=fetch) == 1
    def outage(publisher):
        raise requests.Timeout('fixture')
    assert news.refresh(NOW + timedelta(hours=1), fetcher=outage) == 1
    stored = json.loads(news.CACHE.read_text())
    assert stored['items'][0]['publishedAt'] == '2026-12-02T10:00:00+00:00'
    news.RETIRED.write_text(json.dumps({'urls': [stored['items'][0]['url']]}))
    assert news.read_rows(NOW) == []
    assert news.refresh(NOW + timedelta(days=8), fetcher=outage) == 0
