"""Live Polymarket odds for a race.

See `PolymarketMapping` in app/models/election.py for the stable
race -> Polymarket event pointer (populated once by
ingestion/match_polymarket_markets.py). The odds themselves are never
cached or stored anywhere -- every call here hits Polymarket's public
Gamma API fresh, so a page refresh always shows Polymarket's current
price, per the user's explicit requirement that this update "whenever I
open up/refresh the application."

No API key needed -- Polymarket's Gamma API serves market data publicly
(confirmed live via curl against https://gamma-api.polymarket.com).
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from app.models.election import PolymarketMapping, Race

GAMMA_BASE_URL = "https://gamma-api.polymarket.com"
CLOB_BASE_URL = "https://clob.polymarket.com"

NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
# Strips a trailing party-letter parenthetical off a Polymarket
# groupItemTitle, e.g. "Mike Collins (R)" -> "Mike Collins" -- shared with
# ingestion/match_polymarket_markets.py so both sides of the matching
# logic (initial event discovery, live odds fetch) agree on candidate names.
PARTY_SUFFIX_RE = re.compile(r"\s*\([^)]*\)\s*$")
# Polymarket uses a literal " x " to join names in a paired/combo outcome
# (e.g. a "which two candidates advance to the runoff" market's
# groupItemTitle "Toby Doeden x Larry Rhoden") -- confirmed live against
# South Dakota's governor primary runoff market. Naive last-name matching
# would otherwise false-match that whole title to whichever candidate's
# surname happens to be the last word, so any title containing this
# separator is rejected outright rather than treated as a single candidate.
COMBO_TITLE_RE = re.compile(r"\s+x\s+", re.IGNORECASE)
# A safe (uncompetitive) race's Polymarket market is often priced at the
# PARTY level only -- groupItemTitle literally "Democrat"/"Republican"/
# "Independent" rather than a named candidate (confirmed live: Alabama,
# Mississippi, Montana Senate; Illinois, Maryland Governor, among others).
# Used only as a fallback after name-matching finds nothing for a given
# market, and only ever applied when exactly one of this race's candidates
# belongs to that party family -- see match_markets_to_candidates.
PARTY_TITLE_FAMILY = {
    "democrat": "DEM", "democrats": "DEM", "democratic party": "DEM",
    "republican": "REP", "republicans": "REP", "republican party": "REP",
    "independent": "IND",
}


def last_name(full_name: str) -> str:
    parts = [p for p in full_name.split() if p]
    while len(parts) > 1 and parts[-1].strip(".").lower() in NAME_SUFFIXES:
        parts.pop()
    return parts[-1].lower() if parts else full_name.strip().lower()


def _name_tokens(full_name: str) -> set[str]:
    return {p.strip(".").lower() for p in full_name.split() if p.strip(".")}


def party_family(party: str | None) -> str:
    """Mirrors polling_service.party_family, extended with IND -- matches
    the frontend's partyColorFamily() in race_polling.js/map_app.js."""
    if not party:
        return "OTHER"
    p = party.strip().lower()
    if p.startswith("dem"):
        return "DEM"
    if p.startswith("rep"):
        return "REP"
    if p in ("ind", "independent", "no party preference", "unaffiliated") or "independent" in p:
        return "IND"
    return "OTHER"


def parse_json_field(value):
    """Gamma API returns `outcomes`/`outcomePrices` as JSON-encoded strings
    (e.g. '["0.0745", "0.9255"]'), not native arrays -- confirmed live."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return value


def _real_markets_with_prices(event: dict) -> list[tuple[dict, str, float]]:
    """Every market in `event` with real trading behind it, paired with its
    cleaned title and Yes-price. Shared groundwork for both matching passes
    below."""
    out = []
    for market in event.get("markets") or []:
        volume = market.get("volumeNum") or 0
        if not volume:
            continue
        outcomes = parse_json_field(market.get("outcomes"))
        prices = parse_json_field(market.get("outcomePrices"))
        if not outcomes or not prices or "Yes" not in outcomes:
            continue
        title = (market.get("groupItemTitle") or market.get("question") or "").strip()
        if COMBO_TITLE_RE.search(title):
            continue
        try:
            probability = float(prices[outcomes.index("Yes")])
        except (ValueError, IndexError):
            continue
        out.append((market, title, probability))
    return out


def match_markets_to_candidates(event: dict, candidates: list) -> list[tuple]:
    """Matches `event`'s real, single-candidate markets to `candidates`
    (a Race's Candidate rows). Two passes, in order of confidence:

    1. Last-name match against the market's groupItemTitle (e.g.
       "Mike Collins (R)" -> the Candidate named "Mike Collins"). When
       more than one of this race's candidates shares that last name --
       a real, confirmed case: Alaska's 2026 Senate general has both the
       real incumbent "Dan S. Sullivan" and a different real candidate,
       "Daniel J. Sullivan Jr.", who filed specifically to run against him
       under a confusingly similar name (see
       https://www.adn.com/politics/2026/06/29/alaska-supreme-court-rules-that-dan-j-sullivan-can-appear-on-the-ballot-against-sen-dan-sullivan/)
       -- a bare last-name lookup can't tell them apart, so this instead
       scores every same-last-name candidate by how many of the title's
       OTHER words (first name, middle initial, etc) their full name also
       contains, and only accepts the match when exactly one candidate
       has the strictly-highest score (more than just the shared last
       name). Still ambiguous (a tie, or every candidate scoring only the
       last name) is left unmatched rather than guessed.
    2. For any market left over whose title is a bare party name
       ("Democrat"/"Republican"/"Independent") and any candidate left
       over, matched only when there is EXACTLY ONE unmatched candidate
       in that party family -- so this never has to guess between two
       same-party candidates (a primary's whole field, e.g.), it only
       ever resolves an otherwise-unambiguous single nominee.

    Returns a list of (candidate, title, probability, volume, market) tuples
    -- the raw `market` dict is included so callers that need its
    clobTokenIds (for price history) don't have to re-fetch or re-match.
    """
    unmatched_candidates = {c.id: c for c in candidates}
    by_last_name: dict[str, list] = {}
    for c in candidates:
        by_last_name.setdefault(last_name(c.name), []).append(c)
    matched: list[tuple] = []
    leftover_markets: list[tuple[dict, str, float]] = []

    for market, title, probability in _real_markets_with_prices(event):
        name_part = PARTY_SUFFIX_RE.sub("", title).strip()
        group = by_last_name.get(last_name(name_part)) if name_part else None
        candidate = None
        if group and len(group) == 1:
            candidate = group[0]
        elif group:
            title_tokens = _name_tokens(name_part)
            scored = sorted(group, key=lambda c: len(_name_tokens(c.name) & title_tokens), reverse=True)
            best = len(_name_tokens(scored[0].name) & title_tokens)
            runner_up = len(_name_tokens(scored[1].name) & title_tokens)
            if best > runner_up and best > 1:  # strictly better, and more than just the shared last name
                candidate = scored[0]
        if candidate is not None and candidate.id in unmatched_candidates:
            matched.append((candidate, title, probability, market.get("volumeNum") or 0, market))
            del unmatched_candidates[candidate.id]
        else:
            leftover_markets.append((market, title, probability))

    for market, title, probability in leftover_markets:
        family = PARTY_TITLE_FAMILY.get(title.strip().lower())
        if family is None:
            continue
        family_candidates = [c for c in unmatched_candidates.values() if party_family(c.party) == family]
        if len(family_candidates) != 1:
            continue  # ambiguous (0 or several same-party candidates left) -- skip rather than guess
        candidate = family_candidates[0]
        matched.append((candidate, title, probability, market.get("volumeNum") or 0, market))
        del unmatched_candidates[candidate.id]

    return matched


def fetch_odds_for_race(db: Session, race: Race) -> dict | None:
    """Current Polymarket win-probability odds for each of this race's real
    candidates, matched to the mapped event's markets (see
    match_markets_to_candidates). Returns None -- never a guessed number --
    when there's no mapping for this race yet, Polymarket is unreachable, or
    no market could be confidently matched to a real candidate.
    """
    mapping = db.get(PolymarketMapping, race.id)
    if mapping is None:
        return None

    try:
        resp = httpx.get(f"{GAMMA_BASE_URL}/events/{mapping.event_id}", timeout=8.0)
        resp.raise_for_status()
        event = resp.json()
    except httpx.HTTPError:
        return None

    matches = match_markets_to_candidates(event, list(race.candidates))
    if not matches:
        return None

    odds = [
        {
            "candidate_id": candidate.id,
            "candidate_name": candidate.name,
            "party": candidate.party,
            # Polymarket's own per-outcome market image -- the real photo
            # Polymarket itself shows for this candidate IN THIS EVENT
            # (confirmed live: a market's "image"/"icon" fields are the
            # same real headshot Polymarket's own site displays next to
            # this outcome, e.g. New Hampshire Senate's "Chris Pappas (D)"
            # market carries a real WMUR press-event photo of Pappas,
            # distinct from the "John E. Sununu (R)" market's own real
            # photo). Preferred over this app's own Candidate.photo_url
            # here specifically so the Polymarket panel visually matches
            # what a user would see going directly to Polymarket -- falls
            # back to this app's own sourced photo only when a market
            # genuinely has neither field set.
            "photo_url": _market.get("image") or _market.get("icon") or candidate.photo_url,
            "probability": probability,
            "volume": volume,
        }
        for candidate, _title, probability, volume, _market in matches
    ]
    # A real, sourced photo sorts first (same convention as every other
    # candidate list in this app -- see routes_map.py's _relevance_sort_key),
    # then by real market-implied win probability, same as before.
    odds.sort(key=lambda o: (o["photo_url"] is None, -o["probability"]))
    return {
        "available": True,
        "event_slug": mapping.event_slug,
        "event_url": f"https://polymarket.com/event/{mapping.event_slug}",
        "odds": odds,
    }


def fetch_odds_history_for_race(db: Session, race: Race, start_date: str = "2026-01-01") -> dict | None:
    """Historical Polymarket price series for each of this race's matched
    candidates, for an "odds over time" chart -- same Jan 1, 2026 start
    point as the polling trend chart. Uses Polymarket's public CLOB API
    (confirmed live via curl against https://clob.polymarket.com), which
    keeps the full daily price history per outcome token indefinitely; not
    cached here either, so this is always Polymarket's own historical
    record, fetched fresh.

    A candidate whose own price history call fails is simply omitted from
    `series`/`points` rather than failing the whole response -- partial
    real data beats none.
    """
    mapping = db.get(PolymarketMapping, race.id)
    if mapping is None:
        return None

    try:
        resp = httpx.get(f"{GAMMA_BASE_URL}/events/{mapping.event_id}", timeout=8.0)
        resp.raise_for_status()
        event = resp.json()
    except httpx.HTTPError:
        return None

    matches = match_markets_to_candidates(event, list(race.candidates))
    if not matches:
        return None

    start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())

    # One CLOB request per candidate -- independent of each other, so fired
    # concurrently (a thread pool, not asyncio -- matches this app's
    # sync-throughout style elsewhere) rather than one after another. A
    # 2-candidate race was taking ~1.8s sequentially for what's bounded by
    # a single request's latency once run together.
    to_fetch = []
    for candidate, _title, _probability, _volume, market in matches:
        clob_token_ids = parse_json_field(market.get("clobTokenIds"))
        if clob_token_ids:
            to_fetch.append((candidate, clob_token_ids[0]))  # index 0 == "Yes", matching outcomes[0] -- confirmed live

    def _fetch_history(candidate_token: tuple) -> tuple:
        candidate, yes_token = candidate_token
        try:
            resp = httpx.get(
                f"{CLOB_BASE_URL}/prices-history",
                params={"market": yes_token, "startTs": start_ts, "fidelity": 1440},
                timeout=8.0,
            )
            resp.raise_for_status()
            history = resp.json().get("history") or []
        except httpx.HTTPError:
            history = []
        return candidate, history

    series = []
    points_by_date: dict[str, dict[str, float]] = {}
    with ThreadPoolExecutor(max_workers=max(len(to_fetch), 1)) as pool:
        for candidate, history in pool.map(_fetch_history, to_fetch):
            if len(history) < 2:
                continue
            series.append({"name": candidate.name, "party": candidate.party})
            for point in history:
                date = datetime.fromtimestamp(point["t"], tz=timezone.utc).date().isoformat()
                points_by_date.setdefault(date, {})[candidate.name] = point["p"]

    if not series or len(points_by_date) < 2:
        return None

    points = [{"date": d, "values": points_by_date[d]} for d in sorted(points_by_date)]
    return {
        "available": True,
        "event_slug": mapping.event_slug,
        "event_url": f"https://polymarket.com/event/{mapping.event_slug}",
        "election_date": race.election_date.isoformat() if race.election_date else None,
        "series": series,
        "points": points,
    }


# ---- Brazil's 2026 presidential election (no Race rows, so no PolymarketMapping) ----

BRAZIL_EVENT_ID = "45915"
BRAZIL_EVENT_SLUG = "brazil-presidential-election"
# Polymarket market title -> (name used on the polling pages, party, this app's own photo).
# The two finalists only: every other market in the event has already resolved.
BRAZIL_MARKETS = {
    "Luiz Inácio Lula da Silva": ("Luiz Inácio Lula da Silva", "Workers' Party", "/static/images/brazil_candidates/lula.jpg"),
    "Flávio Bolsonaro": ("Flávio Bolsonaro", "Liberal Party", "/static/images/brazil_candidates/flavio.jpg"),
}


def _fixed_live_markets(event_id: str, listed: dict) -> list[tuple[str, tuple, dict, float]]:
    """(title, info, market, Yes-probability) for each listed candidate's
    still-open market, or [] if Polymarket is unreachable."""
    try:
        resp = httpx.get(f"{GAMMA_BASE_URL}/events/{event_id}", timeout=8.0)
        resp.raise_for_status()
        event = resp.json()
    except httpx.HTTPError:
        return []
    out = []
    for market in event.get("markets") or []:
        title = (market.get("groupItemTitle") or "").strip()
        info = listed.get(title)
        if info is None or market.get("closed"):
            continue
        outcomes = parse_json_field(market.get("outcomes"))
        prices = parse_json_field(market.get("outcomePrices"))
        if not outcomes or not prices or "Yes" not in outcomes:
            continue
        try:
            probability = float(prices[outcomes.index("Yes")])
        except (ValueError, IndexError):
            continue
        out.append((title, info, market, probability))
    return out


def fetch_brazil_odds() -> dict | None:
    """Live Polymarket odds that each finalist wins Brazil's 2026 presidency,
    fetched fresh on every call like the US odds. None when unreachable or no
    finalist market is open -- never a guessed number."""
    return _fixed_odds(BRAZIL_EVENT_ID, BRAZIL_EVENT_SLUG, BRAZIL_MARKETS)


def fetch_brazil_odds_history(start_date: str = "2026-01-01") -> dict | None:
    """Daily Polymarket price history for each finalist, for the odds-over-time
    chart (same CLOB source as fetch_odds_history_for_race)."""
    return _fixed_odds_history(BRAZIL_EVENT_ID, BRAZIL_EVENT_SLUG, BRAZIL_MARKETS, "2026-10-25", start_date)


def _fixed_odds(event_id: str, event_slug: str, listed: dict) -> dict | None:
    markets = _fixed_live_markets(event_id, listed)
    if not markets:
        return None
    odds = [
        {
            "candidate_name": name,
            "party": party,
            "photo_url": photo,
            "probability": probability,
            "volume": market.get("volumeNum") or 0,
        }
        for _title, (name, party, photo), market, probability in markets
    ]
    odds.sort(key=lambda o: -o["probability"])
    return {
        "available": True,
        "event_slug": event_slug,
        "event_url": f"https://polymarket.com/event/{event_slug}",
        "odds": odds,
    }


def _fixed_odds_history(event_id: str, event_slug: str, listed: dict, election_date: str, start_date: str) -> dict | None:
    markets = _fixed_live_markets(event_id, listed)
    if not markets:
        return None
    start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    to_fetch = []
    for _title, (name, party, _photo), market, _p in markets:
        token_ids = parse_json_field(market.get("clobTokenIds"))
        if token_ids:
            to_fetch.append((name, party, token_ids[0]))

    def _history(item: tuple) -> tuple:
        name, party, token = item
        try:
            r = httpx.get(f"{CLOB_BASE_URL}/prices-history", params={"market": token, "startTs": start_ts, "fidelity": 1440}, timeout=8.0)
            r.raise_for_status()
            return name, party, r.json().get("history") or []
        except httpx.HTTPError:
            return name, party, []

    series = []
    points_by_date: dict[str, dict[str, float]] = {}
    with ThreadPoolExecutor(max_workers=max(len(to_fetch), 1)) as pool:
        for name, party, history in pool.map(_history, to_fetch):
            if len(history) < 2:
                continue
            series.append({"name": name, "party": party})
            for point in history:
                day = datetime.fromtimestamp(point["t"], tz=timezone.utc).date().isoformat()
                points_by_date.setdefault(day, {})[name] = point["p"]
    if not series or len(points_by_date) < 2:
        return None
    return {
        "available": True,
        "event_slug": event_slug,
        "event_url": f"https://polymarket.com/event/{event_slug}",
        "election_date": election_date,
        "series": series,
        "points": [{"date": d, "values": points_by_date[d]} for d in sorted(points_by_date)],
    }


# ---- The Gambia's presidential election of 5 December 2026 (no Race rows either) ----

GAMBIA_EVENT_ID = "990168"
GAMBIA_EVENT_SLUG = "gambia-presidential-election-winner"
# The candidates on the final ballot that the event has a market for (its other markets are people who did not stand).
GAMBIA_MARKET_TITLES = ("Adama Barrow", "Ousainou Darboe", "Talib Ahmed Bensouda")


def _gambia_markets() -> dict[str, tuple]:
    from ingestion import gambia_candidates as roster
    from ingestion import portrait_manifest

    return {c["name"]: (c["name"], c["party"], portrait_manifest.canonical_for(c["name"])) for c in roster.CANDIDATES if c["name"] in GAMBIA_MARKET_TITLES}


def fetch_gambia_odds() -> dict | None:
    return _fixed_odds(GAMBIA_EVENT_ID, GAMBIA_EVENT_SLUG, _gambia_markets())


def fetch_gambia_odds_history(start_date: str = "2026-01-01") -> dict | None:
    return _fixed_odds_history(GAMBIA_EVENT_ID, GAMBIA_EVENT_SLUG, _gambia_markets(), "2026-12-05", start_date)


# ---- France's 2027 presidential election (no Race rows, so no PolymarketMapping) ----

FRANCE_EVENT_ID = "79987"
FRANCE_EVENT_SLUG = "next-french-presidential-election"
FRANCE_MAX_CANDIDATES = 8


def _france_declared() -> dict[str, dict]:
    """Declared candidates (ingestion/build_france_candidates.py) by name -> {party, photo}; {} if not built."""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "static" / "data" / "france_candidates.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {c["name"]: {"party": c.get("party"), "photo": c.get("photo")} for c in data.get("candidates", [])}


def _france_live_markets() -> list[tuple[str, dict, dict, float]]:
    """(name, declared-candidate info, market, Yes-probability) for the open markets of declared candidates only
    (the event also prices people who have not declared), best first, or [] if Polymarket is unreachable."""
    declared = _france_declared()
    if not declared:
        return []
    try:
        resp = httpx.get(f"{GAMMA_BASE_URL}/events/{FRANCE_EVENT_ID}", timeout=8.0)
        resp.raise_for_status()
        event = resp.json()
    except httpx.HTTPError:
        return []
    out = []
    for market in event.get("markets") or []:
        name = (market.get("groupItemTitle") or "").strip()
        info = declared.get(name)
        if info is None or market.get("closed"):
            continue
        outcomes = parse_json_field(market.get("outcomes"))
        prices = parse_json_field(market.get("outcomePrices"))
        if not outcomes or not prices or "Yes" not in outcomes:
            continue
        try:
            out.append((name, info, market, float(prices[outcomes.index("Yes")])))
        except (ValueError, IndexError):
            continue
    out.sort(key=lambda m: -m[3])
    return out[:FRANCE_MAX_CANDIDATES]


def fetch_france_odds() -> dict | None:
    """Live Polymarket odds that each declared candidate wins France's 2027 presidency (top
    FRANCE_MAX_CANDIDATES). None when unreachable -- never a guessed number."""
    markets = _france_live_markets()
    if not markets:
        return None
    return {
        "available": True,
        "event_slug": FRANCE_EVENT_SLUG,
        "event_url": f"https://polymarket.com/event/{FRANCE_EVENT_SLUG}",
        "odds": [
            {"candidate_name": name, "party": info["party"], "photo_url": info["photo"],
             "probability": probability, "volume": market.get("volumeNum") or 0}
            for name, info, market, probability in markets
        ],
    }


def fetch_france_odds_history(start_date: str = "2026-01-01") -> dict | None:
    """Daily Polymarket price history for those candidates (same CLOB source as the Brazil chart)."""
    markets = _france_live_markets()
    if not markets:
        return None
    start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    to_fetch = []
    for name, info, market, _p in markets:
        token_ids = parse_json_field(market.get("clobTokenIds"))
        if token_ids:
            to_fetch.append((name, info["party"], token_ids[0]))

    def _history(item: tuple) -> tuple:
        name, party, token = item
        try:
            r = httpx.get(f"{CLOB_BASE_URL}/prices-history", params={"market": token, "startTs": start_ts, "fidelity": 1440}, timeout=8.0)
            r.raise_for_status()
            return name, party, r.json().get("history") or []
        except httpx.HTTPError:
            return name, party, []

    series, points_by_date = [], {}
    with ThreadPoolExecutor(max_workers=max(len(to_fetch), 1)) as pool:
        for name, party, history in pool.map(_history, to_fetch):
            if len(history) < 2:
                continue
            series.append({"name": name, "party": party})
            for point in history:
                day = datetime.fromtimestamp(point["t"], tz=timezone.utc).date().isoformat()
                points_by_date.setdefault(day, {})[name] = point["p"]
    if not series or len(points_by_date) < 2:
        return None
    return {
        "available": True,
        "event_slug": FRANCE_EVENT_SLUG,
        "event_url": f"https://polymarket.com/event/{FRANCE_EVENT_SLUG}",
        "election_date": "2027-04-18",
        "series": series,
        "points": [{"date": d, "values": points_by_date[d]} for d in sorted(points_by_date)],
    }
