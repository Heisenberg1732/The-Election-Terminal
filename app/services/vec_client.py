"""Client and parsers for the Victorian Electoral Commission (VEC) website, used
for the Victorian Legislative Assembly election of Saturday November 28, 2026
and the 2022 election as its baseline.

Source pages (read, not guessed):
  https://www.vec.vic.gov.au/electoral-boundaries/state-districts
      -> the 88 districts, one link each (".../state-districts/<slug>-district")
  https://www.vec.vic.gov.au/results/state-election-results/2022-state-election-results/results-by-district/<slug>-district-results
      -> per district: a "1st pref. votes" table and a "Votes after distribution"
         table (the final count of the preference distribution)
  https://www.vec.vic.gov.au/voting/2026-state-election -> the 2026 timeline

Narracan has no page under the 2022 general election: its election was held as a
supplementary election after a candidate's death, so its result is read from
.../results/state-election-results/state-by-elections-timeline/narracan-district-supplementary-election-results
and labelled as that.

The VEC offers an approval-only XML feed; this client uses its public website.
The published 2026 pages use /results/2026-results/district-election-page,
case-sensitive district links and reversed Party/Candidate preferred-count
columns. Both 2022 and real 2026 pages are replay-tested. Rehearsal figures
must never be published as votes.
"""
from __future__ import annotations

import html
import re
import time
import threading
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from app.services.ecsa_client import person_name

BASE = "https://www.vec.vic.gov.au"
HOSTS = frozenset({'www.vec.vic.gov.au', 'vec.vic.gov.au'})
HEADERS = {"User-Agent": "TheElectionTerminal/1.0 (election results map)"}
DISTRICTS_PAGE = f"{BASE}/electoral-boundaries/state-districts"
RESULT_PAGE = BASE + "/results/state-election-results/2022-state-election-results/results-by-district/{slug}-district-results"
NARRACAN_SUPPLEMENTARY = BASE + "/results/state-election-results/state-by-elections-timeline/narracan-district-supplementary-election-results"
PAUSE_SECONDS = 0.2
_sessions = threading.local()


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _text(cell: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell))).strip()


def fetch(url: str) -> str:
    if not hasattr(_sessions, 'http'):
        _sessions.http = requests.Session()
    response = _sessions.http.get(url, headers=HEADERS, timeout=(4, 12))
    response.raise_for_status()
    if ('/2026-state-election' in url or '/2026-results' in url) and (
        urlsplit(response.url).hostname not in HOSTS
        or not any(p in urlsplit(response.url).path for p in ('/2026-state-election', '/2026-results'))):
        raise ValueError('VEC redirected the current election to a different source/year')
    time.sleep(PAUSE_SECONDS)
    return response.text


def parse_district_list(page_html: str) -> list[str]:
    names = re.findall(r'<a[^>]*state-districts/[a-z0-9-]+-district"[^>]*>([^<]*)</a>', page_html)
    names = sorted({_text(n).removesuffix(" District").strip() for n in names})
    return names


def _tables(page_html: str) -> list[list[list[str]]]:
    out = []
    for t in re.findall(r"<table.*?</table>", page_html, flags=re.S):
        rows = [[_text(c) for c in re.findall(r"<t[hd].*?</t[hd]>", r, flags=re.S)] for r in re.findall(r"<tr.*?</tr>", t, flags=re.S)]
        out.append(rows)
    return out


def _number(text: str) -> int:
    value = int(text.replace(",", ""))
    if value < 0: raise ValueError('Negative VEC vote count')
    return value


def _pct(text: str) -> float:
    value = float(text.rstrip("%"))
    if not 0 <= value <= 100: raise ValueError('Invalid VEC percentage')
    return value


def parse_district_page(page_html: str) -> dict:
    """{'candidates': [...first preferences...], 'final': [...final count...]} from a VEC
    district results page. Raises if the expected tables are missing."""
    first, final = None, None
    for rows in _tables(page_html):
        if not rows or len(rows[0]) < 4:
            continue
        head = rows[0]
        if head[2].startswith("1st pref"):
            first = rows[1:]
        elif head[2].startswith("Votes after distribution"):
            final = rows[1:]
    if first is None:
        raise ValueError("no first-preference table")
    def convert(rows):
        return [{"name": person_name(r[0]), "party": r[1] or "Independent", "votes": _number(r[2]), "pct": _pct(r[3])} for r in rows if len(r) >= 4]
    return {"candidates": convert(first), "final": convert(final) if final else []}


# ---- the 2026 results pages (not published yet) ----

RESULTS_INDEX = f"{BASE}/results/state-election-results"


def find_2026_results_url(index_html: str) -> str | None:
    """The VEC results page for the 2026 state election, once its results index
    links to one (the 2022 one is .../2022-state-election-results; earlier years
    were .../2018-state-election). Returns an absolute URL or None."""
    for link in BeautifulSoup(index_html, 'html.parser').find_all('a', href=True):
        url = urljoin(BASE, link['href'])
        parts = urlsplit(url)
        if (parts.scheme == 'https' and parts.hostname in HOSTS and parts.port in (None,443)
                and not parts.username and not parts.password and re.fullmatch(
            r'/results/(?:state-election-results/2026-state-election(?:-results)?|2026-results(?:/district-election-page)?)/?', parts.path)):
            path = parts.path.rstrip('/')
            if path == '/results/2026-results': path += '/district-election-page'
            return BASE + path
    return None


def district_links(page_html: str, results_url: str) -> dict[str, str]:
    """Use the published case-sensitive 2026 links, not reconstructed slugs."""
    out = {}
    for a in BeautifulSoup(page_html, 'html.parser').find_all('a', href=True):
        url = urljoin(BASE, a['href'])
        p = urlsplit(url)
        if (p.scheme != 'https' or p.hostname not in HOSTS or p.port not in (None, 443)
                or p.username or p.password):
            continue
        if not p.path.startswith(urlsplit(results_url).path.rstrip('/') + '/results-by-district/'):
            continue
        match = re.search(r'/([^/]+)-District-results/?$', p.path, re.I)
        if match:
            out[slug(match[1])] = BASE + p.path
    return out


def verify_district_identity(page_html: str, name: str) -> None:
    heading = BeautifulSoup(page_html, 'html.parser').find('h1')
    text = heading.get_text(' ', strip=True) if heading else ''
    if slug(re.sub(r'\s+district\s+results\s*$', '', text, flags=re.I)) != slug(name):
        raise ValueError('VEC result page belongs to another district')


def source_timestamp(page_html: str) -> str | None:
    text = BeautifulSoup(page_html, 'html.parser').get_text(' ', strip=True)
    match = re.search(r'Last updated:\s*([A-Za-z]+, \d{1,2} [A-Za-z]+ 2026 \d{2}:\d{2}:\d{2})', text)
    if not match: return None
    return datetime.strptime(match[1], '%A, %d %B %Y %H:%M:%S').replace(tzinfo=ZoneInfo('Australia/Melbourne')).isoformat()


def district_url(results_url: str, name: str) -> str:
    return f"{results_url.rstrip('/')}/results-by-district/{slug(name)}-district-results"


def region_links(page_html: str, results_url: str) -> dict[str, dict]:
    """Follow published Council links under this election, never a past year."""
    prefix=(('/results/2026-results/region-election-page/region-summary-page/')
            if '/2026-results' in results_url else urlsplit(results_url).path.rstrip('/')+'/results-by-region/')
    out={}
    for a in BeautifulSoup(page_html,'html.parser').find_all('a',href=True):
        url=urljoin(BASE,a['href'])
        parts=urlsplit(url)
        if (parts.scheme!='https' or parts.hostname not in HOSTS or parts.port not in (None,443)
                or parts.username or parts.password or not parts.path.startswith(prefix)):continue
        match=re.fullmatch(r'([a-z-]+)-region-results/?',parts.path[len(prefix):], re.I)
        if match:
            name=a.get_text(' ',strip=True).removesuffix(' results').strip()
            if name:out[slug(match[1])]={'name':name.removesuffix(' ›'),'url':BASE+parts.path.rstrip('/')}
    return out


def parse_region_page_live(page_html: str) -> dict:
    """Council first preferences and only explicitly declared STV winners.

    Observed on Eastern Victoria 2022. A lead in first preferences does not
    confer any of the five Council seats; preference transfers are essential.
    """
    soup=BeautifulSoup(page_html,'html.parser')
    # The 2026 Council publishes group totals (ATL + BTL), not individual
    # candidates. Do not mistake a group's first preferences for elected seats.
    for rows in _tables(page_html):
        if rows and len(rows[0]) >= 6 and rows[0][1] == 'Group Name':
            _reject_rehearsal(soup)
            groups=[]
            for r in rows[1:]:
                if len(r) < 6: continue
                above, below, votes = _number(r[2]), _number(r[3]), _number(r[4])
                if above + below != votes: raise ValueError('VEC Council group votes do not reconcile')
                groups.append({'name':r[1], 'party':r[1], 'group':r[0], 'votes':votes,
                               'pct':_pct(r[5]), 'aboveTheLine':above, 'belowTheLine':below})
            status=parse_district_status(page_html)
            if status['formal'] is not None and sum(c['votes'] for c in groups) != status['formal']:
                raise ValueError('VEC Council formal votes do not reconcile')
            return {**status, 'candidates':groups, 'final':[], 'electedMembers':[],
                    'declared':False, 'ballotBasis':'group_first_preferences'}
    data=parse_district_page_live(page_html)
    data.pop('elected',None)
    soup=BeautifulSoup(page_html,'html.parser')
    elected=[]
    header=next((h for h in soup.find_all(['h2','h3']) if h.get_text(' ',strip=True)=='Elected members'),None)
    if header:
        for b in header.parent.find_all('b'):
            match=re.fullmatch(r'([1-5])(?:st|nd|rd|th) elected:\s*(.+)',b.get_text(' ',strip=True))
            party=b.find_next_sibling('em')
            if match and party:
                winner={'order':int(match[1]),'name':person_name(match[2]),'party':party.get_text(' ',strip=True)}
                if not any(c['name']==winner['name'] and c['party']==winner['party'] for c in data['candidates']):
                    raise ValueError('VEC Council declaration differs from candidate table')
                elected.append(winner)
    if len({x['order'] for x in elected})!=len(elected) or len({x['name'] for x in elected})!=len(elected):
        raise ValueError('Duplicate VEC Council declaration')
    return {**data,'electedMembers':elected,'declared':len(elected)==5}


def _lines(page_html: str) -> list[str]:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page_html, flags=re.S)
    return [html.unescape(re.sub(r"\s+", " ", ln)).strip() for ln in re.sub(r"<[^>]+>", "\n", text).split("\n") if ln.strip()]


def _after(lines: list[str], label: str) -> str | None:
    for i, ln in enumerate(lines):
        if ln.startswith(label) and i + 1 < len(lines):
            return lines[i + 1]
    return None


def parse_district_status(page_html: str) -> dict:
    """Enrolment, formal and informal votes and the elected member (when the page
    names one) from a VEC district results page; any of them may be None."""
    lines = _lines(page_html)

    def num(text):
        m = re.match(r"([\d,]+)", text or "")
        return int(m.group(1).replace(",", "")) if m else None

    elected = None
    for i, ln in enumerate(lines):
        if ln == "Elected member" and i + 2 < len(lines):
            elected = {"name": person_name(lines[i + 1]), "party": lines[i + 2]}
            break
    def labelled(label):
        for i, line in enumerate(lines):
            if line.startswith(label):
                inline=line[len(label):].lstrip(': ')
                return num(inline or (lines[i+1] if i+1<len(lines) else ''))
        return None
    return {
        "enrolment": labelled("Total enrolled voters") or labelled("Total enrolment as at close of rolls"),
        "formal": labelled("Formal votes"),
        "informal": labelled("Informal votes"),
        "elected": elected,
    }


def _reject_rehearsal(soup):
    notices = soup.find_all(['h1', 'h2']) + soup.select('[role="alert"]')
    if any(re.search(r'\b(test results|test data|simulated results|rehearsal)\b', n.get_text(' ', strip=True), re.I) for n in notices):
        raise ValueError('VEC rehearsal/test results are not production returns')


def parse_district_page_live(page_html: str) -> dict:
    """A district page as the count comes in: the first-preference table plus the
    best later count the page shows -- a "Votes after distribution" table, or a
    two-candidate-preferred table (4 columns whose third header mentions
    "preferred") -- and the status block."""
    soup = BeautifulSoup(page_html, 'html.parser')
    _reject_rehearsal(soup)
    first, later = None, None
    for rows in _tables(page_html):
        if not rows or len(rows[0]) < 4:
            continue
        third = rows[0][2].lower()
        if third.startswith("1st pref"):
            first = rows[1:]
        elif third.startswith("votes after distribution") or "preferred" in third:
            # VEC reversed Party/Candidate in the 2026 preferred-count table.
            later = [[r[1],r[0],*r[2:]] for r in rows[1:] if len(r)>=4] if rows[0][0].lower()=='party' else rows[1:]
    status = parse_district_status(page_html)
    if first is None:
        if status['formal'] or status['elected']:
            raise ValueError('VEC publishes a count but its first-preference table was not parsed')
        return {"candidates": [], "final": [], **status}

    def convert(rows):
        return [{"name": person_name(r[0]), "party": r[1] or "Independent", "votes": _number(r[2]), "pct": _pct(r[3])} for r in rows if len(r) >= 4]

    candidates, final = convert(first), convert(later) if later else []
    identities = {(c['name'], c['party']) for c in candidates}
    if len(identities) != len(candidates):
        raise ValueError('Duplicate VEC candidate identity')
    if status['formal'] is not None and sum(c['votes'] for c in candidates) != status['formal']:
        raise ValueError('VEC first preferences do not reconcile to formal votes')
    if any((c['name'], c['party']) not in identities for c in final):
        raise ValueError('VEC preference count differs from the candidate roster')
    if status['elected'] and (status['elected']['name'], status['elected']['party']) not in identities:
        raise ValueError('VEC declaration differs from the candidate roster')
    return {"candidates": candidates, "final": final, **status}
