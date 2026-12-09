"""Free publisher RSS refresh for the ticker; no AI calls or paid API.

Published time, never retrieval time, controls expiry. A story already read stays
until its own expiry even after it has dropped off its feed (some feeds hold only
a few hours of news), or while its source is unreachable. Links are publisher
links, not scraped article bodies. Curated retirements live in ticker_retired.json.
The feeds and the words that tie a story to a country are in news_sources.py.

How old a story may be: a results or counting story, 48 hours; any other, 7 days.
A country with too few of those may be topped up (by ticker_service, which shows
each such story's date) with ordinary stories up to 30 days old. Once a country
has voted, stories published before its election day are dropped.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
import hashlib
import html
import json
from pathlib import Path
import re
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import requests

from app.services.news_sources import ALIASES, ELSEWHERE, SOURCES
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / 'data/election_news.json'
RETIRED = ROOT / 'app/static/data/ticker_retired.json'
USER_AGENT = 'election-map-builder/1.0 (public news RSS)'
ARCHIVE_DAYS = 30
REFRESH_SECONDS = 1800
STORIES_KEPT_PER_COUNTRY = 60
MAX_TITLE = 220

RESULTS = re.compile(r'\b(?:results?|counting|counted|recount|exit poll|polls? (?:open|close|closed)|projected winner)\b', re.I)
POLITICS = re.compile(
    r"\b(?:elect(?:s|ed|ion|ions|oral|orate|ing)?|re-?elect\w*|ballots?|recounts?|referendums?|referenda|vot(?:e|es|ed|er|ers|ing)|runoffs?|"
    r"parliament\w*|president\w*|prime minister|premier|minister\w*|ministry|cabinet|coalitions?|government\w*|govt|opposition|lawmakers?|"
    r"legislat\w+|senat\w+|congress\w*|deputy|deputies|assembly|council(?:l?ors?)?|mayors?|governors?|political|politics|politicians?|"
    r"part(?:y|ies)|candida\w+|campaign\w*|constitution\w*|bill|budget\w*|tax(?:es)?|policy|policies|reforms?|protest\w*|sanctions?|"
    r"diplomat\w*|ambassadors?|summit|treaty|court|prosecutors?|corruption|impeach\w*|resign\w*|coup|junta|ceasefire|peace talks|"
    r"defen[cs]e|military|migration|immigration|asylum)\b", re.I)
POLITICS_CASED = re.compile(
    r'\b(?:PM|MPs?|EU|NATO|UN|ASEAN|IMF|Knesset|Riigikogu|Saeima|Seimas|Sejm|Althing|Eduskunta|Riksdag|Folketing|Bundestag|Duma|Majlis|'
    r'Kurultai|Storting|Hural|Khural|Cortes|Senedd|Holyrood|Stormont|Kenesh|Mejlis)\b')
# A political word used for something else.
NOT_POLITICAL_USE = re.compile(
    r'\b(?:energy|power|phone|electricity|water|utility|gas|medical|franc)[- ]bills?\b|\bbudget (?:airlines?|flights?|hotels?)\b|'
    r'\b(?:brand|tourism|goodwill) ambassador\b|\b(?:year-end|office|dinner) party\b', re.I)
# On the U.S. ticker a story has to be about the country's own politics, not everything an American agency did that day.
US_POLITICS = re.compile(
    r'\b(?:Congress\w*|Senat\w+|House|Representative|governor\w*|Republicans?|Democrats?|Democratic|GOP|elect\w+|voters?|ballots?|recount|runoff|'
    r'White House|Supreme Court|court|judge|Trump|Vance|administration|lawmakers?|shutdown|campaign|mayor|primar(?:y|ies)|redistricting)\b', re.I)
OFF_TOPIC = re.compile(
    r'\b(?:football|soccer|cricket|rugby|basketball|volleyball|handball|netball|hockey|tennis|golf|boxing|swimming|marathon|cycling|chess|'
    r'olympic\w*|olympiad|paralympic\w*|world cup|championships?|premier league|champions league|derby|match(?:es)?|coach|striker|'
    r'midfielder|goalkeeper|athlet\w+|medals?|tournament|FIFA|UEFA|AFCON|UFC|TKO|film|movie|cinema|box office|album|concert|festival|'
    r'singer|rapper|actor|actress|celebrity|fashion|Eurovision|recipe|restaurant|dining|horoscope|lottery|weather|christmas|santa|zoo|'
    r'museum|exhibition|paintings?|futbol|fútbol|bàsquet|esquí|nadal|navidad|noël|concierto|película)\b', re.I)
# Round-ups, live blogs and columns: they go stale at once or are not news.
NOT_A_STORY = re.compile(
    r'^(?:observances|morning|evening|daily|weekly|today in|news in|live|watch|listen|opinion|editorial|letters?|photos?|how to|how easy|when to)\b|'
    r'\b(?:as it happened|digest|briefing|newsletter|in pictures|podcast|crossword|quiz|what we know today|celebrates)\b|\breview [–-]|[–-] (?:video|cartoon)$', re.I)
# Phrases that contain a country's word but are about somewhere else.
_NOT_THE_COUNTRY = {
    'Mexico': re.compile(r'New Mexico|Gulf of Mexico'),
    'United Kingdom': re.compile(r'British Columbia|British Virgin'),
    'United States': re.compile(r'(?:Latin|South|North|Central) American?'),
}


def _moment(published):
    if isinstance(published, datetime):
        return published if published.tzinfo else published.replace(tzinfo=timezone.utc)
    return datetime.combine(published, datetime.min.time(), tzinfo=timezone.utc)


def fresh(text, published, now):
    moment = _moment(published)
    ttl = timedelta(hours=48) if RESULTS.search(text) else timedelta(days=7)
    return moment <= now and now - moment <= ttl


def usable(text, published, now):
    """Fresh, or an ordinary (not results) story recent enough to top up a country with little news."""
    if fresh(text, published, now):
        return True
    moment = _moment(published)
    return not RESULTS.search(text) and moment <= now and now - moment <= timedelta(days=ARCHIVE_DAYS)


# Words that only another language uses (Spanish, Portuguese, Catalan, French, Italian, German, Dutch); words English shares ("a", "in", "me", "die") are left out.
FOREIGN_WORDS = frozenset(
    "el los las del una unos unas para por con ante sobre entre hasta desde pero como también su sus al lo es son fue ha han hay "
    "o os as da dos das não nao uma uns são sao pelo pela pelos pelas "
    "els amb per als dels una uns les aquest aquesta "
    "le les des du et est sont pour dans une qui que sur pas aux ce cette ses ont avec mais "
    "il di che della delle degli gli nel nella sono con per "
    "der das und ist nicht ein eine mit von zu auf für fuer bei nach über ueber auch wird werden sind "
    "het een van voor niet zijn".split())
ENGLISH_WORDS = frozenset(
    "the a an and or of to in on at for from by with as is are was were be been has have had will would could should not no new says say said after before over "
    "under into out up down about than that this these those it its his her their our your who whom what when where why how more most less amid against "
    "between during across near off".split())
NON_LATIN = re.compile(r'[\u0370-\u03ff\u0400-\u052f\u0530-\u058f\u0590-\u06ff\u0700-\u08ff\u0900-\u0dff\u0e00-\u0eff\u1000-\u109f\u10a0-\u10ff\u1100-\u11ff\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]')


def is_english(title):
    """Whether a headline is in English. A headline written in another script, or whose own words are the other languages' function words rather than English ones,
    is not. (Names, places and party names carry no such words, so a headline made only of them counts as English.)"""
    letters = sum(c.isalpha() for c in title) or 1
    if len(NON_LATIN.findall(title)) / letters > 0.2:
        return False
    words = re.findall(r"[^\W\d_]+(?:['\u2019-][^\W\d_]+)*", title.lower())
    foreign = sum(w in FOREIGN_WORDS for w in words)
    english = sum(w in ENGLISH_WORDS for w in words)
    return not (foreign >= 2 and foreign > english) and not (foreign == 1 and english == 0 and len(words) <= 4)


@lru_cache(maxsize=512)
def _words(names):
    return re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r')(?!\w)')


def mentions(text, country):
    masked = _NOT_THE_COUNTRY[country].sub(' ', text) if country in _NOT_THE_COUNTRY else text
    return bool(_words(ALIASES.get(country, (country,))).search(masked))


def _about_somewhere_else(title, country):
    elsewhere = tuple(w for w in ELSEWHERE if not (country == 'United States' and w == 'Georgia'))
    return bool(_words(elsewhere).search(title)) or any(mentions(title, other) for other in ALIASES if other != country)


# Who a headline is about. A headline that names places is about the one it leads with (and those joined to it: "Nepal, Japan discuss ...",
# "Latvia and Canada to team up ...") or about where the thing happens ("... deal in Hungary"). One that merely mentions a country later on
# ("Zelenskyy urges pressure on Russia", "Pentagon official meets Japanese counterpart") belongs to the country it leads with, not to this one.
_JOINED = re.compile(r'^\s*(?:,|&|\+|/|-|–|—|and|vs\.?|,\s*and)\s*$', re.I)
_HAPPENS_IN = re.compile(r'(?<!\w)(?:in|at|inside|across|within|throughout|into)\s+(?:the\s+)?$', re.I)


@lru_cache(maxsize=20000)
def _places(title, skip_georgia):
    """Every place a headline names, left to right, as (start, end, country or None for a place with no ticker). Longest name wins an overlap."""
    found = []
    for country, names in ALIASES.items():
        mask = _NOT_THE_COUNTRY.get(country)
        text = mask.sub(lambda m: ' ' * len(m.group(0)), title) if mask else title
        found.extend((m.start(), m.end(), country) for m in _words(names).finditer(text))
    elsewhere = tuple(w for w in ELSEWHERE if not (skip_georgia and w == 'Georgia'))
    found.extend((m.start(), m.end(), None) for m in _words(elsewhere).finditer(title))
    found.sort(key=lambda span: (span[0], span[0] - span[1]))
    places, reached = [], 0
    for span in found:
        if span[0] >= reached:
            places.append(span)
            reached = span[1]
    return tuple(places)


@lru_cache(maxsize=40000)
def about(title, country):
    """False when the headline is led by another country's affairs and this country is only mentioned along the way.
    A headline that names no place at all is left to the feed's own rules (a domestic outlet's "Parliament passes budget")."""
    places = _places(title, country == 'United States')
    if not places:
        return True
    leading = [places[0]]
    for place in places[1:]:
        if _JOINED.match(title[leading[-1][1]:place[0]]):
            leading.append(place)
        else:
            break
    return any(who == country and (place in leading or _HAPPENS_IN.search(title[:start]))
               for place in places for start, _end, who in [place])


def _political(title, summary):
    title, summary = NOT_POLITICAL_USE.sub(' ', title), NOT_POLITICAL_USE.sub(' ', summary)
    if POLITICS.search(title) or POLITICS_CASED.search(title):
        return True
    # A headline with no political word needs three different ones in its summary.
    return len({m.group(0).lower() for pattern in (POLITICS, POLITICS_CASED) for m in pattern.finditer(summary)}) >= 3


def countries_for(source, title, summary):
    """Which countries' tickers a story belongs on (see news_sources.py for the three kinds of feed)."""
    if len(title) > MAX_TITLE or OFF_TOPIC.search(title) or NOT_A_STORY.search(title):
        return []
    if source.language != 'en' or not is_english(title):          # English headlines only (owner, 2026-12-09): none is translated or rewritten
        return []
    if source.publisher == 'The Guardian' and ' | ' in title:           # a signed column
        return []
    political = _political(title, summary)
    us_politics = bool(US_POLITICS.search(title))          # "Trump", "Democrats" or "the House" is politics on a U.S. story, and only there
    if not political and not us_politics:
        return []
    if source.kind == 'world':
        found = [country for country in ALIASES if country != 'United States' and mentions(title, country)]
    else:
        country = source.countries[0]
        named = mentions(title + '. ' + summary, country)
        found = [country] if named or (source.kind == 'local' and not _about_somewhere_else(title, country)) else []
    return [country for country in found if (us_politics if country == 'United States' else political) and about(title, country)]


def retired_urls():
    try:
        return set(json.loads(RETIRED.read_text(encoding='utf-8')).get('urls', []))
    except (OSError, ValueError, TypeError):
        return set()


def _published(fields):
    """The story's own publication time, with its time zone; None if the feed gives none (it never becomes "today")."""
    for name, reader in (('pubDate', parsedate_to_datetime), ('date', lambda v: datetime.fromisoformat(v.replace('Z', '+00:00')))):
        value = (fields.get(name) or '').strip()
        if value:
            try:
                moment = reader(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if moment.tzinfo is not None:
                return moment.astimezone(timezone.utc)
    return None


def _plain(value):
    return ' '.join(html.unescape(re.sub('<[^>]*>', ' ', html.unescape(value or ''))).split())


def parse_feed(body, source, countries, now):
    if len(body) > 2_000_000 or b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
        raise ValueError('Unsafe or oversized news feed')
    tree = ET.fromstring(body.lstrip())
    result = []
    items = [element for element in tree.iter() if element.tag.rsplit('}', 1)[-1] == 'item']          # RSS 2.0 and RDF alike
    for item in items[:100]:
        fields = {}
        for child in item:
            fields.setdefault(child.tag.rsplit('}', 1)[-1], child.text or '')
        title = _plain(fields.get('title'))
        link = fields.get('link', '').strip()
        published = _published(fields)
        if published is None or not title or not usable(title, published, now):
            continue
        if urlsplit(link).scheme != 'https' or urlsplit(link).hostname not in source.hosts:
            continue
        for country in countries_for(source, title, _plain(fields.get('description'))[:600]):
            if country in countries:
                result.append({'country': country, 'title': title, 'url': link, 'publisher': source.publisher,
                               'publishedAt': published.isoformat(), 'feed': source.url})
    return result


def fetch_feed(source):
    with requests.get(source.url, timeout=(4, 12), stream=True, allow_redirects=False, headers={'User-Agent': USER_AGENT}) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError('RSS redirect is not a reviewed source')
        chunks, size = [], 0
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > 2_000_000:
                raise ValueError('Oversized news feed')
            chunks.append(chunk)
        return b''.join(chunks)


_cache_read = {'key': None, 'rows': []}


def _stored_rows():
    """The cache file's stories, parsed once each time the file changes (every open page asks for the ticker)."""
    try:
        stat = CACHE.stat()
        key = (str(CACHE), stat.st_mtime_ns, stat.st_size)
        if key == _cache_read['key']:
            return _cache_read['rows']
        items = json.loads(CACHE.read_text(encoding='utf-8')).get('items', [])
    except (OSError, ValueError, TypeError, AttributeError):
        return []
    rows = []
    for item in items:
        try:
            published = datetime.fromisoformat(item['publishedAt'])
            rows.append(SimpleNamespace(id='rss-' + hashlib.sha256(item['url'].encode()).hexdigest()[:16],
                headline=item['title'], country=item['country'], published_at=published.date(), moment=published,
                source_url=item['url'], source_name=item['publisher']))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    _cache_read.update(key=key, rows=rows)
    return rows


def read_rows(now, countries=None):
    retired = retired_urls()
    return [row for row in _stored_rows()
            if (countries is None or row.country in countries) and row.source_url not in retired and usable(row.headline, row.moment, now)
            and is_english(row.headline) and about(row.headline, row.country)]          # also stories stored before this rule: a foreign story never reaches a ticker


_election_days = {'read': 0.0, 'dates': {}}


def election_dates():
    """Every dated national election the app's own calendar holds, by country. Re-read at most every ten minutes."""
    if time.monotonic() - _election_days['read'] > 600 or not _election_days['read']:
        dates = {}
        try:
            from app.services import election_calendar_service as calendar
            events = calendar._result_file_events() + calendar._manifest_events()[0] + calendar._js_constant_events()
            for event in events:
                if event.get('country') in ALIASES and event.get('date'):
                    dates.setdefault(event['country'], set()).add(date.fromisoformat(event['date']))
        except Exception:            # the ticker never fails because the calendar could not be read
            dates = {}
        _election_days.update(read=time.monotonic(), dates=dates)
    return _election_days['dates']


def overtaken_by_election(country, published, today):
    """True for a story written before an election that has since been held (within the archive window)."""
    held = [day for day in election_dates().get(country, ()) if today - timedelta(days=ARCHIVE_DAYS) <= day < today]
    return bool(held) and published < max(held)


def refresh(now=None, fetcher=fetch_feed):
    from app.services.ticker_service import COUNTRY_SCOPE_NAMES
    now = now or datetime.now(timezone.utc)
    countries = set(COUNTRY_SCOPE_NAMES.values()) | {'United States'}
    try:
        old = json.loads(CACHE.read_text(encoding='utf-8')).get('items', [])
    except (OSError, ValueError):
        old = []

    def read(source):
        try:
            return source, parse_feed(fetcher(source), source, countries, now), None
        except (requests.RequestException, ET.ParseError, ValueError) as exc:
            return source, [], type(exc).__name__

    # Earlier stories first, so that a feed's current wording of the same story replaces them. A feed no longer listed takes its stories with it.
    listed = {source.url for source in SOURCES}
    failures, records = {}, [row for row in old if row.get('feed') in listed]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for source, rows, error in pool.map(read, SOURCES):
            if error:
                failures[source.url] = error
            records.extend(rows)
    records = [row for row in records if usable(row['title'], datetime.fromisoformat(row['publishedAt']), now) and is_english(row['title'])]
    unique = {(row['country'], row['url']): row for row in records}
    kept, per_country = [], {}
    for row in sorted(unique.values(), key=lambda r: datetime.fromisoformat(r['publishedAt']), reverse=True):
        per_country[row['country']] = per_country.get(row['country'], 0) + 1
        if per_country[row['country']] <= STORIES_KEPT_PER_COUNTRY:
            kept.append(row)
    atomic_write_json(CACHE, {'checkedAt': now.isoformat(), 'failedSources': failures, 'items': kept})
    return len(kept)


async def run_forever():
    from app.services.job_registry import jobs
    while True:
        error = None
        try:
            await jobs.to_thread('election_news', refresh)
        except Exception as exc:
            error = exc
        jobs.beat('election_news', error=error, next_in_seconds=REFRESH_SECONDS)
        await asyncio.sleep(REFRESH_SECONDS)
