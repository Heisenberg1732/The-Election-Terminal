"""Free publisher RSS refresh for the ticker; no AI calls or paid API.

Published time, never retrieval time, controls expiry. A failed source retains
its last good stories only until their original expiry. Links are publisher
links, not scraped article bodies. Curated retirements live in ticker_retired.json.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
import json
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

import requests

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / 'data/election_news.json'
RETIRED = ROOT / 'app/static/data/ticker_retired.json'
SOURCES = {
    'BBC': ('https://feeds.bbci.co.uk/news/world/rss.xml', {'www.bbc.co.uk', 'www.bbc.com', 'bbc.com'}),
    'The Guardian': ('https://www.theguardian.com/world/rss', {'www.theguardian.com'}),
    'Al Jazeera': ('https://www.aljazeera.com/xml/rss/all.xml', {'www.aljazeera.com', 'aljazeera.com'}),
}
POLITICS = re.compile(r'\belect(?:ion|ions|oral|orate)\b|\bballot|\brecount|\bparliament|\bpresident|\bprime minister|\bcoalition|\bgovernment|\bvote(?:s|rs|d)?\b', re.I)
RESULTS = re.compile(r'\b(?:results?|counting|counted|recount|exit poll|polls? (?:open|close|closed)|projected winner)\b', re.I)


def fresh(text, published, now):
    if isinstance(published, datetime):
        moment = published if published.tzinfo else published.replace(tzinfo=timezone.utc)
    else:
        moment = datetime.combine(published, datetime.min.time(), tzinfo=timezone.utc)
    ttl = timedelta(hours=48) if RESULTS.search(text) else timedelta(days=7)
    return moment <= now and now - moment <= ttl


def retired_urls():
    try:
        return set(json.loads(RETIRED.read_text(encoding='utf-8')).get('urls', []))
    except (OSError, ValueError, TypeError):
        return set()


def parse_feed(body, publisher, countries, now):
    if len(body) > 2_000_000 or b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
        raise ValueError('Unsafe or oversized news feed')
    tree = ET.fromstring(body)
    result = []
    aliases = {'United States': ['United States', 'US', 'U.S.', 'American'], 'United Kingdom': ['United Kingdom', 'UK', 'British'],
               'Germany': ['Germany', 'German'], 'Spain': ['Spain', 'Spanish'], 'New Zealand': ['New Zealand'],
               'Morocco': ['Morocco', 'Moroccan'], 'Algeria': ['Algeria', 'Algerian']}
    for item in tree.findall('.//item')[:100]:
        title = html.unescape(re.sub('<[^>]*>', '', item.findtext('title') or '')).strip()
        description = html.unescape(re.sub('<[^>]*>', '', item.findtext('description') or ''))
        link = (item.findtext('link') or '').strip()
        try:
            published = parsedate_to_datetime(item.findtext('pubDate') or '')
            if published.tzinfo is None:
                continue
            published = published.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            continue  # Missing publication date never becomes "today".
        if urlsplit(link).scheme != 'https' or urlsplit(link).hostname not in SOURCES[publisher][1]:
            continue
        if not title or not POLITICS.search(title + ' ' + description) or not fresh(title, published, now):
            continue
        text = title + ' ' + description
        for country in countries:
            if any(re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', text, re.I) for alias in aliases.get(country, [country])):
                result.append({'country': country, 'title': title, 'url': link, 'publisher': publisher, 'publishedAt': published.isoformat()})
    return result


def fetch_feed(publisher):
    with requests.get(SOURCES[publisher][0], timeout=(4, 12), stream=True, allow_redirects=False,
                      headers={'User-Agent': 'TheElectionTerminal/1.0 (public news RSS)'}) as response:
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


def read_rows(now):
    try:
        records = json.loads(CACHE.read_text(encoding='utf-8')).get('items', [])
    except (OSError, ValueError, TypeError):
        return []
    retired = retired_urls()
    result = []
    for item in records:
        try:
            published = datetime.fromisoformat(item['publishedAt'])
            if item['url'] in retired or not fresh(item['title'], published, now):
                continue
            result.append(SimpleNamespace(id='rss-' + hashlib.sha256(item['url'].encode()).hexdigest()[:16],
                headline=item['title'], country=item['country'], published_at=published.date(),
                source_url=item['url'], source_name=item['publisher']))
        except (KeyError, TypeError, ValueError):
            continue
    return result


def refresh(now=None, fetcher=fetch_feed):
    from app.services.ticker_service import COUNTRY_SCOPE_NAMES
    now = now or datetime.now(timezone.utc)
    countries = set(COUNTRY_SCOPE_NAMES.values()) | {'United States'}
    try:
        old = json.loads(CACHE.read_text(encoding='utf-8')).get('items', [])
    except (OSError, ValueError):
        old = []
    def read(publisher):
        try:
            return publisher, parse_feed(fetcher(publisher), publisher, countries, now), None
        except (requests.RequestException, ET.ParseError, ValueError) as exc:
            return publisher, [], type(exc).__name__
    failures, records = {}, []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for publisher, rows, error in pool.map(read, SOURCES):
            if error:
                failures[publisher] = error
                records.extend(row for row in old if row.get('publisher') == publisher)
            else:
                records.extend(rows)
    records = [row for row in records if fresh(row['title'], datetime.fromisoformat(row['publishedAt']), now)]
    unique = {(row['country'], row['url']): row for row in records}
    atomic_write_json(CACHE, {'checkedAt': now.isoformat(), 'failedSources': failures, 'items': list(unique.values())})
    return len(unique)


async def run_forever():
    from app.services.job_registry import jobs
    while True:
        error = None
        try:
            await jobs.to_thread('election_news', refresh)
        except Exception as exc:
            error = exc
        jobs.beat('election_news', error=error, next_in_seconds=3600)
        await asyncio.sleep(3600)
