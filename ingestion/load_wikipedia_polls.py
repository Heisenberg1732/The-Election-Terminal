"""Populate Poll/PollResponse rows from Wikipedia's "Opinion polling" tables
for 2026 Senate/Governor/House races — a free, no-key, genuinely public API
(MediaWiki's action API), used in place of a paid/nonexistent polling API.
Every inserted row carries the exact source_url Wikipedia's own citation
gives for that poll, so provenance traces back to the original pollster
release, not to Wikipedia itself.

Scope: SENATE/GOVERNOR/HOUSE/HOUSE_SPECIAL GENERAL races, plus GOVERNOR
PRIMARY races with a real party (DEM/REP) on the race and every
HOUSE_SPECIAL PRIMARY (partisan or blanket -- see below) — races with 2+
active candidates only (an uncontested race has no polling to speak of).
A partisan-office primary with no party (a blanket/jungle primary, or a
third-party primary) is skipped rather than guessed at: Wikipedia doesn't
have one clean "primary" section to point at in that case. HOUSE_SPECIAL
is the deliberate exception — a party-less HOUSE_SPECIAL race is a genuine
nonpartisan blanket special election (California's own system), which
does have one clean, real section to point at, just under different
heading names (see below).

Every office type/shape resolves to a genuinely different Wikipedia page
SHAPE, confirmed live against real pages before writing this:
  - Senate: one page per race ("2026 United States Senate election in
    {state}"), "General election" as a top-level (level-2) heading.
  - Governor: one page per race ("2026 {state} gubernatorial election"),
    "General election" AND "Democratic primary"/"Republican primary" all
    top-level headings on the SAME page -- and critically, "Polling"
    itself sits at a DIFFERENT heading depth from one section to the next
    on the very same page (e.g. Wisconsin 2026: directly under "Democratic
    primary" at depth 3, but nested inside a "Governor" sub-heading under
    "Republican primary" at depth 4) -- there is no single fixed depth to
    regex for.
  - House: ONE page covers every district in a state at once, titled
    "2026 United States House of Representatives elections in {state}"
    (plural) for a multi-district state, each district its own "District
    N" top-level heading wrapping its own "General election"/"{Party}
    primary" sub-headings -- except a genuinely at-large state (Vermont,
    Wyoming, ...), which instead gets the SINGULAR "... election in
    {state}" title with no "District N" wrapper at all, flat like the
    Senate/Governor shape.
  - House Special: one page per district ("2026 {state}'s {Nth}
    congressional district special election"), confirmed live for
    California's 14th district -- flat, like Senate/Governor (the whole
    page already is one district, no "District N" wrapper needed). A
    nonpartisan/blanket special (California's real system: no partisan
    primary at all, just a multi-candidate "first round" then a top-two
    runoff) uses its OWN heading vocabulary confirmed on that same page --
    "First round" for this app's PRIMARY-with-no-party stage, "Runoff" for
    its GENERAL stage -- completely different from every other office
    type's "General election"/"{Party} primary" language, since it's
    describing a genuinely different electoral process, not an arbitrary
    Wikipedia wording choice. A partisan HOUSE_SPECIAL race (confirmed
    real in this app's data for other states, e.g. Florida's) reuses the
    ordinary "General election"/"{Party} primary" convention instead --
    unverified against a real partisan special's own page (none of this
    app's other HOUSE_SPECIAL states had a discoverable Wikipedia page as
    of this writing), but a wrong guess here just yields "no usable
    polling section," never mismatched data.

Because of the Governor-primary depth issue, section-finding here walks
the page's real heading tree (see _heading_outline/_find_heading) rather
than hardcoding a heading depth or a fixed "General election > Polling"
path. Only the "General election"/"{Party} primary"/"First round"/"Runoff"
> "Polling" section is parsed — NOT the aggregate-of-aggregates table some
pages also show (RealClearPolitics/Silver Bulletin/etc. rows), since this
app already computes its own aggregate at read time from individual Poll
rows (see routes_map.py) and inserting someone else's aggregate as if it
were a single poll would double-count. A "Hypothetical polling"
subsection (a matchup against a candidate who didn't end up running) is
also excluded — it doesn't correspond to this app's actual Race/Candidate
rows.

Runoffs: a Race with `is_runoff=True` (this app's own flag — a first-round
primary or blanket top-N contest that didn't produce an outright winner)
points at a "Runoff" sub-heading nested one level inside its first round's
own section (e.g. "Republican primary" > "Runoff" > "Polling"), confirmed
live against the 2026 US Senate election in Georgia page — NOT a section
of its own, and NOT the same "Polling" heading as the first round's own
(unrunoffed) polling, which sits earlier in the same container. A general
(post-general) runoff follows the same nesting by assumption (no real
GENERAL+is_runoff race exists yet to check against, since none can be
known before the Nov 3 general itself happens) rather than by separate
live verification — again, a wrong assumption here just yields no polling
section, not a mismatched one.

Dedup: a poll already present for a race on the same field_end_date is
skipped, whichever source loaded it first (hand-curated polls.csv or an
earlier run of this script) — see field_end_date-only dedup note below for
why this errs toward skipping over duplicating.

Usage:
  python -m ingestion.load_wikipedia_polls [--state AK] [--office SENATE] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import date
from html import unescape
from pathlib import Path

import requests
from sqlalchemy import and_, or_

from app.services.local_places import LOCAL_PLACE_FIPS
from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Poll, PollResponse, Race, State
from app.services import polling_review_queue
from app.services.race_calling_service import same_cycle_races
from app.services.survey_identity import SAME, UNCERTAIN, SurveyRecord, aliases_from_rules, review_item
from app.services.survey_identity import decide as decide_survey
from ingestion.load_civicapi import STATE_NAMES

# A city's Mayor race has no state article: it has its own, with a "Primary" and a "Runoff" section that each hold a "Polling" one. `names` maps a poll column to the
# name the official results use.
CITY_ARTICLES = {
    ("91", 2026): {"title": "2026 Los Angeles mayoral election", "sections": {ElectionType.PRIMARY: ["Primary"], ElectionType.GENERAL: ["Runoff"]},
                   "names": {"Rae Huang": "Rae Chen Huang"}},
    ("92", 2026): {"title": "2026 St. Petersburg, Florida, mayoral election", "sections": {ElectionType.PRIMARY: ["First round"], ElectionType.GENERAL: ["Runoff"]},
                   "names": {"Ken Welch": "Kenneth T. Welch", "Maria Scruggs": "Maria Lynne Scruggs"}},
    ("86", 2026): {"title": "2026 Lexington, Kentucky mayoral election", "sections": {ElectionType.GENERAL: ["General election"]},
                   "names": {"Raquel Carter": "Raquel E. Carter"}},
    # One first-round field under the page's own "Opinion polling" heading ([] = the whole page).
    ("A1", 2027): {"title": "2027 Chicago mayoral election", "sections": {ElectionType.PRIMARY: []}, "heading": "Opinion polling", "names": {}},
}

API = "https://en.wikipedia.org/w/api.php"
# Wikipedia's API etiquette explicitly asks for a descriptive UA with contact
# info -- generic/anonymous UAs get throttled harder. See
# https://meta.wikimedia.org/wiki/User-Agent_policy
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}
SESSION = requests.Session()


def get_with_retry(params: dict, attempts: int = 6) -> requests.Response:
    delay = 5.0
    for attempt in range(attempts):
        # A transient DNS/connection blip (confirmed as the real cause of a
        # ConnectionError that killed a full run partway through -- Wi-Fi
        # drop, not anything Wikipedia-side) is retried exactly like a 429,
        # rather than propagating and losing whatever's left of a batch
        # that can take 30+ minutes end to end.
        try:
            resp = SESSION.get(API, params=params, headers=HEADERS, timeout=20)
        except requests.exceptions.ConnectionError as exc:
            if attempt == attempts - 1:
                raise
            print(f"  (connection error, waiting {delay:.0f}s: {exc.__class__.__name__})")
            time.sleep(delay)
            delay *= 2
            continue
        if resp.status_code != 429:
            resp.raise_for_status()
            return resp
        retry_after = resp.headers.get("Retry-After")
        wait = float(retry_after) if retry_after else delay
        print(f"  (429, waiting {wait:.0f}s...)")
        time.sleep(wait)
        delay *= 2
    resp.raise_for_status()
    return resp

MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
)


_ALIAS_RULES = Path(__file__).resolve().parent / "pollster_aliases.json"
_alias_of_cache = None


def _reviewed_alias_of():
    """The reviewed pollster-alias mapping (ingestion/pollster_aliases.json; empty until an alias has been reviewed with evidence), loaded once."""
    global _alias_of_cache
    if _alias_of_cache is None:
        try:
            organizations = json.loads(_ALIAS_RULES.read_text(encoding="utf-8")).get("organizations", [])
        except (OSError, ValueError):
            organizations = []
        _alias_of_cache = aliases_from_rules(organizations)
    return _alias_of_cache


def normalize_name(name: str) -> str:
    return "".join(ch.lower() for ch in name if ch.isalnum())


def _try_titles(candidates: list[str]) -> str | None:
    for candidate in candidates:
        resp = get_with_retry({
            "action": "query", "titles": candidate, "format": "json", "redirects": 1,
        })
        pages = resp.json().get("query", {}).get("pages", {})
        for page in pages.values():
            if "missing" not in page:
                return page.get("title")
    return None


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def resolve_page_title(office_type: OfficeType, state_name: str, district: str | None = None, year: int = 2026) -> tuple[str, bool] | None:
    """Returns (title, is_flat). is_flat=True means the page has no
    "District N" heading wrapper -- always true for Senate/Governor (one
    race, one page); for House, true only for an at-large state (Vermont,
    Wyoming, ...), which gets the SINGULAR "... election in {state}" title
    with sections directly at top level, same flat shape as Senate/
    Governor -- a multi-district state's page is titled with the PLURAL
    "elections" and wraps each district in its own "District N" heading
    (confirmed live: both title forms are real, and Wikipedia is
    consistent about which one exists for a given state -- never both).
    HOUSE_SPECIAL is flat too -- its page already covers exactly one
    district, so there's no "District N" wrapper to walk through.
    """
    if office_type == OfficeType.SENATE:
        title = _try_titles([f"{year} United States Senate election in {state_name}"])
        return (title, True) if title else None
    if office_type == OfficeType.HOUSE:
        title = _try_titles([f"{year} United States House of Representatives elections in {state_name}"])
        if title:
            return title, False
        title = _try_titles([f"{year} United States House of Representatives election in {state_name}"])
        return (title, True) if title else None
    if office_type == OfficeType.HOUSE_SPECIAL:
        if not district or not district.lstrip("0"):  # "00"/"0"/None -- no real at-large HOUSE_SPECIAL seen yet
            return None
        title = _try_titles([
            f"{year} {state_name}'s {_ordinal(int(district))} congressional district special election"
        ])
        return (title, True) if title else None
    title = _try_titles([f"{year} {state_name} gubernatorial election"])
    return (title, True) if title else None


# The revision id of each page as it was last fetched (set by fetch_wikitext): the incremental collector (app/services/polling_scheduler.py) remembers it per page, so a check only re-reads a
# page whose revision moved. Within one sweep every page is fetched once however many races read it (a statewide House page serves every district), and a title that resolved once is not looked up again.
PAGE_REVISIONS: dict[str, int | None] = {}
_PAGE_CACHE: dict[str, str | None] | None = None
_TITLE_CACHE: dict[tuple, tuple[str, bool]] = {}
_TITLE_MISSES: set[tuple] | None = None


def fetch_wikitext(title: str) -> str | None:
    resp = get_with_retry({
        "action": "parse", "page": title, "prop": "wikitext|revid", "format": "json",
    })
    data = resp.json()
    if "error" in data:
        return None
    PAGE_REVISIONS[title] = data["parse"].get("revid")
    return data["parse"]["wikitext"]["*"]


def _fetch_wikitext_once(title: str) -> tuple[str | None, bool]:
    """(wikitext, whether it came over the network): the sweep's per-run page cache, so one page serves every race that reads it."""
    if _PAGE_CACHE is not None and title in _PAGE_CACHE:
        return _PAGE_CACHE[title], False
    text = fetch_wikitext(title)
    if _PAGE_CACHE is not None:
        _PAGE_CACHE[title] = text
    return text, True


def _resolve_once(office_type: OfficeType, state_name: str, district: str | None, year: int = 2026) -> tuple[tuple[str, bool] | None, bool]:
    key = (office_type, state_name, district if office_type == OfficeType.HOUSE_SPECIAL else None, year)
    if key in _TITLE_CACHE:
        return _TITLE_CACHE[key], False
    if _TITLE_MISSES is not None and key in _TITLE_MISSES:
        return None, False
    resolved = resolve_page_title(office_type, state_name, district, year)
    if resolved is None:
        if _TITLE_MISSES is not None:
            _TITLE_MISSES.add(key)
    else:
        _TITLE_CACHE[key] = resolved
    return resolved, True


def _heading_outline(wikitext: str) -> list[dict]:
    """Every heading in the page as {depth, title, start, end}, where
    `start`/`end` bound that heading's own CONTENT (from just after its
    heading line to the start of the next heading at an equal-or-shallower
    depth, or end of document) -- lets a caller walk the page's real
    nesting rather than assuming any fixed depth for a given section name
    (see the module docstring: "Polling" itself sits at different depths
    from one section to the next on the same real Governor page).
    """
    matches = list(re.finditer(r"^(={2,6})\s*(.+?)\s*\1\s*$", wikitext, re.M))
    outline = []
    for i, m in enumerate(matches):
        depth = len(m.group(1))
        content_end = len(wikitext)
        for later in matches[i + 1:]:
            if len(later.group(1)) <= depth:
                content_end = later.start()
                break
        outline.append({"depth": depth, "title": m.group(2).strip(), "start": m.end(), "end": content_end})
    return outline


def _find_heading(outline: list[dict], title_re: str, container: dict | None = None) -> dict | None:
    """First heading matching `title_re` (case-insensitive, whole title)
    whose own heading line falls within `container`'s content range --
    None searches the whole page."""
    for h in outline:
        if container is not None and not (container["start"] <= h["start"] < container["end"]):
            continue
        if re.fullmatch(title_re, h["title"], re.I):
            return h
    return None


def extract_polling_wikitext(wikitext: str, section_path: list[str], heading: str = "Polling") -> str | None:
    """Walks `section_path` (e.g. ["District 6", "General election"] for a
    House race, or just ["Democratic primary"] for a flat-page primary)
    down the page's real heading tree, then returns the text of a
    "Polling" heading found anywhere within the final segment -- trimmed
    at a "Hypothetical polling" heading if one is nested inside it.
    """
    outline = _heading_outline(wikitext)
    container = None
    for title in section_path:
        container = _find_heading(outline, re.escape(title), container)
        if container is None:
            return None

    polling = _find_heading(outline, re.escape(heading), container)
    if polling is None:
        return None
    text = wikitext[polling["start"]:polling["end"]]
    hypo = _find_heading(outline, r"Hypothetical polling", polling)
    if hypo is not None:
        text = wikitext[polling["start"]:hypo["start"]]
    return text


def split_wikitables(section_text: str) -> list[str]:
    tables = []
    depth = 0
    start = None
    i = 0
    while i < len(section_text):
        if section_text[i:i + 2] == "{|":
            if depth == 0:
                start = i
            depth += 1
            i += 2
            continue
        if section_text[i:i + 2] == "|}":
            depth -= 1
            i += 2
            if depth == 0 and start is not None:
                tables.append(section_text[start:i])
                start = None
            continue
        i += 1
    return tables


def tidy_city_wikitext(wikitext: str) -> str:
    """A city's article writes tables the reader below does not take as they are: a caption line ("|+") reads as a first header cell and shifts every column, and a citation
    named without quotes (<ref name=Jul27>) gives no address. Only city articles are passed through here, so the state races are read as before."""
    wikitext = re.sub(r"^[ \t]*\|\+.*$", "", wikitext, flags=re.M)
    return re.sub(r"""(<ref\s+name\s*=\s*)([^\s"'/>]+)""", r'\1"\2"', wikitext)


def build_ref_map(full_wikitext: str) -> dict[str, str]:
    """Maps a named <ref name="X">...full citation...</ref> to the URL in
    its {{cite web|url=...}} (or bare url= in {{cite news}}), so a later
    shorthand <ref name="X"/> reuse can be resolved back to the same URL.
    """
    ref_map: dict[str, str] = {}
    for m in re.finditer(r'<ref\s+name="([^"]+)"\s*>(.*?)</ref>', full_wikitext, re.S):
        name, body = m.group(1), m.group(2)
        url_m = re.search(r"url=([^|}\s][^|}]*)", body)
        if url_m:
            ref_map[name] = url_m.group(1).strip()
    return ref_map


def extract_row_source_url(cell_text: str, ref_map: dict[str, str]) -> str | None:
    inline = re.search(r'<ref(?:\s+name="[^"]+")?\s*>(.*?)</ref>', cell_text, re.S)
    if inline:
        url_m = re.search(r"url=([^|}\s][^|}]*)", inline.group(1))
        if url_m:
            return url_m.group(1).strip()
    named = re.search(r'<ref\s+name="([^"]+)"\s*/>', cell_text)
    if named:
        return ref_map.get(named.group(1))
    return None


def clean_cell(text: str) -> str:
    text = re.sub(r"<ref[^>]*/?>.*?</ref>|<ref[^>]*/>", "", text, flags=re.S)
    text = re.sub(r"\{\{efn[^}]*\}\}", "", text, flags=re.I)
    text = re.sub(r"\{\{party shading/\w+\}\}", "", text, flags=re.I)
    text = re.sub(r"\{\{(?:smaller|small|nowrap)\|([^{}]*)\}\}", r"\1", text, flags=re.I)  # text-size/no-wrap wrappers keep their content
    text = re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text)  # wikilinks
    text = re.sub(r"<br\s*/?>", " ", text)
    text = re.sub(r"'''?", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    # A wikitable cell can carry one or more attributes before the pipe
    # that actually separates them from the content -- style="...", rowspan
    # (quoted "2" or bare 2), colspan, in any combination/order, with or
    # without spaces between them (e.g. `style="text-align:left;" rowspan=2|
    # Glengariff Group`). Matching the general shape once, rather than each
    # attribute as its own one-off pattern, is what the earlier three-line
    # version missed -- it never handled two attributes on the same cell.
    text = re.sub(r'^\s*(?:[a-zA-Z][\w-]*\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s|]+)\s*)+\|', "", text)
    text = unescape(text)
    return text.strip(" |\n\t")


def _split_outside_braces(text: str, sep_re: str) -> list[str]:
    """Splits text on sep_re, but only where the split point sits outside
    any {{...}} template -- a wikitable's own real same-line "||"/"!!"
    cell separator convention would otherwise also fire on a template's
    own internal, unrelated pipe syntax. Confirmed live and real: Russian
    Wikipedia's own real Duma results page uses `{{Нп5|Name||en|
    EnglishName}}` (a "name with no article yet" template) for one real
    candidate (District 7's Kutluguzhin) -- that template's own real
    EMPTY second parameter is written as a bare "||", which a brace-blind
    same-line split wrongly read as a second real table cell boundary,
    corrupting that one real row's own party/name columns."""
    pattern = re.compile(sep_re)
    parts: list[str] = []
    depth = 0
    last = 0
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("{{", i):
            depth += 1
            i += 2
            continue
        if text.startswith("}}", i):
            depth = max(0, depth - 1)
            i += 2
            continue
        if depth == 0:
            m = pattern.match(text, i)
            if m:
                parts.append(text[last:i])
                i = m.end()
                last = i
                continue
        i += 1
    parts.append(text[last:])
    return parts


def parse_table_rows(table_wikitext: str) -> tuple[list[str], list[list[str]]]:
    """A wikitable's cells are usually one per physical line (`!`-prefixed
    for a header row, `|`-prefixed for a data row, `|-` between rows), with
    `!!`/`||` as a rarer same-line separator this app's target tables don't
    use but is still handled (see _split_outside_braces for a real same-
    line edge case this needs guarding against). A raw (unprefixed) line
    is a continuation of the previous cell's wikitext -- long citation
    templates sometimes wrap; a genuinely multi-line `{{Template\n|param1
    \n|param2}}` is handled the same way via brace_depth below, even
    though its own real parameter lines start with "|" too.
    """
    header: list[str] = []
    rows: list[list[str]] = []
    current: list[str] = []
    seen_header = False
    brace_depth = 0

    def flush():
        nonlocal header, seen_header, current
        if not current:
            return
        if not seen_header:
            header = current
            seen_header = True
        else:
            rows.append(current)
        current = []

    for raw_line in table_wikitext.split("\n"):
        line = raw_line.strip()
        if brace_depth > 0:
            if current:
                current[-1] += " " + line
            brace_depth = max(0, brace_depth + line.count("{{") - line.count("}}"))
            continue
        if not line or line.startswith("{|") or line.startswith("|}"):
            continue
        if line.startswith("|-"):
            flush()
            continue
        if line.startswith("!"):
            current.extend(_split_outside_braces(line[1:], r"!!"))
            brace_depth = max(0, brace_depth + line.count("{{") - line.count("}}"))
            continue
        if line.startswith("|"):
            current.extend(_split_outside_braces(line[1:], r"(?<!\|)\|\|(?!\|)"))
            brace_depth = max(0, brace_depth + line.count("{{") - line.count("}}"))
            continue
        if current:
            current[-1] += " " + line
        brace_depth = max(0, brace_depth + line.count("{{") - line.count("}}"))
    flush()
    header = [clean_cell(h) for h in header]
    return header, rows


DATE_RANGE_RE = re.compile(
    rf"(?:({MONTHS})\s+)?(\d{{1,2}})\s*[–‒\-]\s*(?:({MONTHS})\s+)?(\d{{1,2}}),?\s*(\d{{4}})"
)
SINGLE_DATE_RE = re.compile(rf"({MONTHS})\s+(\d{{1,2}}),?\s*(\d{{4}})")
MONTH_NUM = {m: i + 1 for i, m in enumerate(MONTHS.split("|"))}


def parse_field_end_date(raw: str) -> date | None:
    raw = clean_cell(raw)
    m = DATE_RANGE_RE.search(raw)
    if m:
        start_month, _start_day, end_month, end_day, year = m.groups()
        month_name = end_month or start_month
        if month_name is None:
            return None
        return date(int(year), MONTH_NUM[month_name], int(end_day))
    m = SINGLE_DATE_RE.search(raw)
    if m:
        month_name, day, year = m.groups()
        return date(int(year), MONTH_NUM[month_name], int(day))
    return None


def parse_sample(raw: str) -> tuple[int | None, str | None]:
    raw = clean_cell(raw)
    n_m = re.search(r"([\d,]+)", raw)
    n = int(n_m.group(1).replace(",", "")) if n_m else None
    pop_m = re.search(r"\((LV|RV|A)\)", raw)
    pop = pop_m.group(1) if pop_m else None
    return n, pop


def parse_pct(raw: str) -> float | None:
    cleaned = clean_cell(raw)
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", cleaned)
    if not m:
        return None
    return round(float(m.group(1)) / 100, 4)


def house_effect_from_pollster(raw: str) -> tuple[str, str | None]:
    """Returns (display_name_without_party_tags, house_effect_party) --
    party only set when EVERY firm named in the pollster string shares the
    same single (R) or (D) tag; a bipartisan pairing like "Firm A (R)/Firm B
    (D)" has no net lean to attribute, so it's left blank rather than guessed.
    """
    tags = set(re.findall(r"\((R|D)\)", raw))
    display = re.sub(r"\s*\((R|D)\)", "", raw).strip()
    # "REP"/"DEM", not the bare "R"/"D" tag matched above -- the hand-curated
    # polls.csv convention (and _apply_house_effect's party_family() match
    # against it) both expect the full code; a bare letter silently fails
    # that equality check and the house-effect correction becomes a no-op.
    code_to_party = {"R": "REP", "D": "DEM"}
    return display, (code_to_party[tags.pop()] if len(tags) == 1 else None)


_PARTY_PRIMARY_HEADING = {"DEM": "Democratic primary", "REP": "Republican primary"}

# Confirmed live (2026 California's 14th congressional district special
# election): a nonpartisan/blanket special election -- California's own
# real system, not an arbitrary Wikipedia wording choice -- uses this
# vocabulary instead of "General election"/"{Party} primary" for its two
# stages: a multi-candidate "First round" (this app's PRIMARY, party=None
# on a HOUSE_SPECIAL race) followed by a top-two "Runoff" (this app's
# GENERAL). Only applies to a genuinely blanket district (see
# _is_blanket_house_special) -- a partisan HOUSE_SPECIAL race (real in
# this app's data for other states, e.g. Florida/Georgia/New Jersey/Texas)
# falls through to the ordinary heading convention below instead.
_BLANKET_SPECIAL_HEADING = {ElectionType.PRIMARY: "First round", ElectionType.GENERAL: "Runoff"}


def _is_blanket_house_special(race: Race) -> bool:
    """True when this HOUSE_SPECIAL race's district ran a nonpartisan
    blanket primary (California's real system) rather than the ordinary
    partisan-primary-then-general shape. A GENERAL race carries no party
    of its own EITHER way (a general is always one combined race, blanket
    district or not) -- race.party alone can't distinguish them, so a
    GENERAL race instead checks its sibling PRIMARY race(s) on the same
    Office, which do carry the real signal (party set = partisan, party
    None = blanket).
    """
    if race.election_type == ElectionType.PRIMARY:
        return race.party is None
    return any(r.election_type == ElectionType.PRIMARY and r.party is None for r in same_cycle_races(race))


def section_path_for_race(race: Race, is_flat: bool) -> list[str] | None:
    """The heading path to walk (see extract_polling_wikitext) for this
    specific race's own section on its resolved page. None means this
    race has no single clean Wikipedia section to point at -- a
    blanket/jungle or third-party primary (race.party not DEM/REP), never
    guessed at rather than picking an arbitrary section.
    """
    if race.office.type == OfficeType.HOUSE_SPECIAL and _is_blanket_house_special(race):
        heading = _BLANKET_SPECIAL_HEADING.get(race.election_type)
        return [heading] if heading else None

    if race.election_type == ElectionType.GENERAL:
        base = ["General election"]
    else:
        heading = _PARTY_PRIMARY_HEADING.get(race.party)
        if heading is None:
            return None
        base = [heading]

    if race.is_runoff:
        # Confirmed live (2026 US Senate election in Georgia): a runoff's
        # own "Polling"/"Results" sit under a "Runoff" sub-heading nested
        # ONE level inside the first-round section, not as a section of
        # their own -- e.g. "Republican primary" > "Runoff" > "Polling",
        # alongside a separate, earlier "Republican primary" > "Polling"
        # for the first round itself. This app has no real GENERAL+runoff
        # race yet to verify against (none can exist before the Nov 3
        # general happens) -- assumed to follow the same nesting since
        # it's a Wikipedia-wide editorial convention, not one specific to
        # primaries; if a page ever doesn't follow it, this just reports
        # "no usable polling section" rather than mismatching first-round
        # and runoff polls.
        base = base + ["Runoff"]

    if not is_flat:
        # Multi-district House page only -- Wikipedia's own heading text is
        # the plain integer ("District 6"), not the zero-padded Office.district
        # ("06") this app stores to match Census/FEC's own convention.
        return [f"District {int(race.office.district)}"] + base
    return base


def process_race(db, race: Race, state_abbr: str, dry_run: bool) -> dict:
    stats = {"inserted": 0, "skipped_dup": 0, "skipped_no_match": 0, "status": None}
    city = CITY_ARTICLES.get((race.office.state_fips, race.election_date.year))
    if city:
        title, section_path = city["title"], city["sections"].get(race.election_type)
        stats["fetched"] = False
    else:
        state_name = STATE_NAMES[state_abbr]
        resolved, resolve_fetched = _resolve_once(race.office.type, state_name, race.office.district, race.election_date.year if race.office.type != OfficeType.HOUSE_SPECIAL else 2026)
        stats["fetched"] = resolve_fetched
        if resolved is None:
            stats["status"] = "no wikipedia page found"
            return stats
        title, is_flat = resolved
        section_path = section_path_for_race(race, is_flat)
    stats["title"] = title

    if section_path is None:
        stats["status"] = "no single primary section to target (blanket/third-party primary)"
        return stats

    wikitext, page_fetched = _fetch_wikitext_once(title)
    stats["fetched"] = stats["fetched"] or page_fetched
    if wikitext is None:
        stats["status"] = "wikitext fetch failed"
        return stats
    stats["revid"] = PAGE_REVISIONS.get(title)
    if city:
        wikitext = tidy_city_wikitext(wikitext)

    section = extract_polling_wikitext(wikitext, section_path, (city or {}).get("heading", "Polling"))
    if section is None:
        stats["status"] = f"no {' > '.join(section_path)} > Polling section"
        return stats
    if city:
        section = re.split(r"^={3,6}\s*False polling", section, flags=re.M | re.I)[0]        # the article's own account of an invented poll is never read as one

    ref_map = build_ref_map(wikitext)
    candidates = {normalize_name(c.name): c for c in race.candidates if not c.withdrawn}
    for column, name in (city["names"] if city else {}).items():
        if normalize_name(name) in candidates:
            candidates[normalize_name(column)] = candidates[normalize_name(name)]
    # Every survey already stored for the race, with what identifies it (see app/services/survey_identity.py): a new row is a duplicate only of the SAME pollster's survey; another firm's
    # poll that happens to end the same day is a different survey, and a label that merely might be the same firm goes to the review queue instead of being inserted or dropped.
    stored = []
    for p in db.query(Poll).filter(Poll.race_id == race.id).all():
        stored.append(SurveyRecord(
            p.pollster, p.field_end_date, p.sample_size, {str(r.candidate_id): r.pct for r in p.responses}, p.population, p.rcv_stage,
        ))
    race_label = f"{state_abbr} {race.office.type.value}{' ' + race.office.district if race.office.district else ''} {race.election_type.value}{' ' + race.party if race.party else ''}"
    review_items: list[dict] = []

    tables = split_wikitables(section)
    used_individual_table = False
    for table_wikitext in tables:
        header, rows = parse_table_rows(table_wikitext)
        if not any("sample" in h.lower() for h in header):
            continue  # the "Aggregate polls" table -- deliberately skipped
        used_individual_table = True

        # Map each header column index to a Candidate, by normalized name
        # match against the header text (party tag / line breaks already
        # stripped by clean_cell during header parsing).
        col_candidate: dict[int, Candidate] = {}
        for i, h in enumerate(header):
            key = normalize_name(re.sub(r"\((D|R|I)\)$", "", h))
            cand = candidates.get(key)
            if cand:
                col_candidate[i] = cand

        pollster_idx = 0
        date_idx = next((i for i, h in enumerate(header) if "date" in h.lower()), None)
        sample_idx = next((i for i, h in enumerate(header) if "sample" in h.lower()), None)

        for row in rows:
            if len(row) < 3 or date_idx is None or sample_idx is None:
                continue
            if len(row) <= max(pollster_idx, date_idx, sample_idx):
                continue
            pollster_raw = clean_cell(row[pollster_idx])
            if not pollster_raw or pollster_raw.lower().startswith("average"):
                continue
            field_end_date = parse_field_end_date(row[date_idx])
            if field_end_date is None:
                continue
            source_url = extract_row_source_url(row[pollster_idx], ref_map)
            if not source_url:
                continue  # never insert a poll we can't cite

            sample_size, population = parse_sample(row[sample_idx])
            pollster, house_effect_party = house_effect_from_pollster(pollster_raw)

            responses = []
            for i, cand in col_candidate.items():
                if i >= len(row):
                    continue
                pct = parse_pct(row[i])
                if pct is not None:
                    responses.append((cand, pct))
            if len(responses) < 2:
                stats["skipped_no_match"] += 1
                continue

            incoming = SurveyRecord(pollster, field_end_date, sample_size, {str(cand.id): pct for cand, pct in responses}, population, None)
            verdict, match = decide_survey(incoming, stored, alias_of=_reviewed_alias_of())
            if verdict == SAME:
                stats["skipped_dup"] += 1
                continue
            if verdict == UNCERTAIN:
                stats["skipped_uncertain"] = stats.get("skipped_uncertain", 0) + 1
                review_items.append(review_item(race_label, incoming, match, source_url))
                continue

            stored.append(incoming)
            stats["inserted"] += 1
            if not dry_run:
                poll = Poll(
                    race_id=race.id, pollster=pollster, field_end_date=field_end_date,
                    source_url=source_url, sample_size=sample_size, population=population,
                    house_effect_party=house_effect_party, house_effect_pts=None,
                )
                db.add(poll)
                db.flush()
                for cand, pct in responses:
                    db.add(PollResponse(poll_id=poll.id, candidate_id=cand.id, pct=pct))

    if review_items and not dry_run:
        polling_review_queue.add(review_items)
    stats["status"] = "ok" if used_individual_table else "no individual-polls table found"
    return stats


def main(state_filter: list[str] | None, office_filter: list[str] | None, dry_run: bool, race_ids: list[int] | None = None) -> dict:
    """The sweep. `race_ids` limits it to those races (the incremental collector passes the races on pages whose revision moved); the summary lists each page it read with its revision and races."""
    global _PAGE_CACHE, _TITLE_MISSES
    init_db()
    _PAGE_CACHE, _TITLE_MISSES = {}, set()
    db = SessionLocal()
    try:
        offices = [OfficeType[o] for o in office_filter] if office_filter else [
            OfficeType.SENATE, OfficeType.GOVERNOR, OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL,
        ]
        query = (
            db.query(Race)
            .join(Office)
            .execution_options(all_election_years=True)          # the year filter below replaces the request scope
            .filter(
                Office.type.in_(offices),
                # A city's Mayor is filed as GOVERNOR and has no state article: only a city with its own article (CITY_ARTICLES) is read.
                or_(Office.state_fips.notin_(LOCAL_PLACE_FIPS), Office.state_fips.in_([fips for fips, _ in CITY_ARTICLES])),
                # 2026: every office asked for. Later cycles: Senate and governor races only (their own year's article), where early polls are published.
                or_(Race.election_date < date(2027, 1, 1), Office.type.in_((OfficeType.SENATE, OfficeType.GOVERNOR))),
                or_(
                    Race.election_type == ElectionType.GENERAL,
                    and_(Office.type == OfficeType.GOVERNOR, Race.election_type == ElectionType.PRIMARY, Race.party.isnot(None)),
                    Office.state_fips.in_([fips for fips, _ in CITY_ARTICLES]),          # a city's primary names no party
                    # Unlike Governor, a party-less HOUSE_SPECIAL primary isn't
                    # skipped -- it's California's real nonpartisan blanket
                    # special, which section_path_for_race DOES have a clean
                    # section for (see _BLANKET_SPECIAL_HEADING), so both
                    # partisan and blanket HOUSE_SPECIAL primaries go through.
                    and_(Office.type == OfficeType.HOUSE_SPECIAL, Race.election_type == ElectionType.PRIMARY),
                ),
            )
        )
        races = [r for r in query.all() if len([c for c in r.candidates if not c.withdrawn]) >= 2]

        fips_to_abbr = {s.fips: s.abbr for s in db.query(State).all()}
        if state_filter:
            races = [r for r in races if fips_to_abbr.get(r.office.state_fips) in state_filter]
        if race_ids is not None:
            wanted = set(race_ids)
            races = [r for r in races if r.id in wanted]

        totals = {"inserted": 0, "skipped_dup": 0, "skipped_no_match": 0, "skipped_uncertain": 0}
        no_page, no_section = [], []
        pages: dict[str, dict] = {}

        for race in races:
            abbr = fips_to_abbr[race.office.state_fips]
            stats = process_race(db, race, abbr, dry_run)
            district_label = (
                f" D{race.office.district}" if race.office.type in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL) else ""
            )
            party_label = f" {race.party}" if race.party else ""
            runoff_label = " RUNOFF" if race.is_runoff else ""
            label = f"{abbr} {race.office.type.value}{district_label} {race.election_type.value}{party_label}{runoff_label}"
            if stats["status"] == "no wikipedia page found":
                no_page.append(label)
            elif stats["status"] is not None and (
                stats["status"].startswith("no ") and "Polling section" in stats["status"]
                or stats["status"] == "no individual-polls table found"
                or stats["status"] == "no single primary section to target (blanket/third-party primary)"
            ):
                no_section.append(label)
            else:
                print(f"{label}: +{stats['inserted']} polls ({stats['skipped_dup']} dup, {stats['skipped_no_match']} unmatched)")
            for k in totals:
                totals[k] += stats.get(k, 0)
            if stats.get("title") and stats.get("revid") is not None:
                page = pages.setdefault(stats["title"], {"races": [], "revid": stats["revid"]})
                page["races"].append(race.id)
            if not dry_run:
                db.commit()  # per-race, so a later rate-limit abort keeps prior progress
            if stats.get("fetched"):
                time.sleep(2.0)  # polite to Wikipedia's API (a race served from the page already fetched this run makes no request, so it waits for nothing)

        print("\n=== Summary ===")
        print(f"Races checked: {len(races)}")
        print(f"Polls inserted: {totals['inserted']}")
        print(f"Skipped as already-covered (same race+date): {totals['skipped_dup']}")
        print(f"Rows skipped (couldn't match candidates): {totals['skipped_no_match']}")
        print(f"No Wikipedia page found: {len(no_page)} -> {no_page}")
        print(f"No usable polling section: {len(no_section)} -> {no_section}")
        return {
            "races_checked": len(races),
            "inserted": totals["inserted"],
            "skipped_dup": totals["skipped_dup"],
            "skipped_no_match": totals["skipped_no_match"],
            "skipped_uncertain": totals["skipped_uncertain"],
            "no_page": no_page,
            "no_section": no_section,
            "pages": pages,
        }
    finally:
        _PAGE_CACHE, _TITLE_MISSES = None, None
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", action="append", dest="states", help="Limit to specific state abbr(s)")
    parser.add_argument(
        "--office", action="append", dest="offices", choices=["SENATE", "GOVERNOR", "HOUSE", "HOUSE_SPECIAL"],
        help="Limit to specific office type(s) -- e.g. --office HOUSE for just the ~435 House races",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    main(args.states, args.offices, args.dry_run)
