"""Live Kalshi odds for a race (replaces the Polymarket odds the polling pages used to show).

See `KalshiMapping` in app/models/election.py for the stable race -> Kalshi event pointer (populated by ingestion/match_kalshi_markets.py).
The odds themselves are never stored: every call here asks Kalshi's public trade API fresh (answers are shared for a few seconds by
`security.upstream_cache` in routes_map.py), so a page refresh shows Kalshi's current price.

No API key is needed -- Kalshi serves market data publicly (https://api.elections.kalshi.com/trade-api/v2: /events/{ticker}, and
/series/{series}/markets/{market}/candlesticks for the price history).

What a number means: a Kalshi "Yes" contract pays $1 if the candidate wins, so its price is the market-implied chance of winning.
An open market shows the middle of its best bid and ask (or, when those are far apart or missing, the last trade); a market Kalshi has
already settled shows the result (100% / 0%). A market nobody has traded is not listed.

Photographs: Kalshi sends none. Every candidate is shown with the photograph the rest of the site uses for that person (the results
maps and the polls), so a person is the same picture in all three places.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from app.models.election import KalshiMapping, Race

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
SITE_URL = "https://kalshi.com/markets"

NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
# Strips a trailing party-letter parenthetical off a market title, e.g. "Mike Collins (R)" -> "Mike Collins".
PARTY_SUFFIX_RE = re.compile(r"\s*\([^)]*\)\s*$")
# A paired / combined outcome ("A x B", "A and B") is a different bet than "who wins": never treated as one candidate.
COMBO_TITLE_RE = re.compile(r"\s+(?:x|and|&)\s+", re.IGNORECASE)
# A safe race's market is often priced for the PARTY (before it settles Kalshi's title is "Democratic party" / "Republican party"),
# used only as a fallback after name matching, and only when exactly one candidate of that party family is left.
PARTY_TITLE_FAMILY = {
    "democrat": "DEM", "democrats": "DEM", "democratic party": "DEM", "democratic": "DEM",
    "republican": "REP", "republicans": "REP", "republican party": "REP",
    "independent": "IND", "independent party": "IND",
}
SETTLED_STATUSES = {"settled", "finalized", "determined"}
MAX_SPREAD = 0.10          # a wider bid/ask gap than this is not a price: the last trade is used instead


def _clean_name(full_name: str) -> str:
    """A name without a trailing "(REP)"-style party tag (some feeds append one to the candidate's name)."""
    return PARTY_SUFFIX_RE.sub("", full_name).strip()


def last_name(full_name: str) -> str:
    parts = [p for p in _clean_name(full_name).split() if p]
    while len(parts) > 1 and parts[-1].strip(".").lower() in NAME_SUFFIXES:
        parts.pop()
    return parts[-1].lower() if parts else full_name.strip().lower()


def _name_tokens(full_name: str) -> set[str]:
    return {p.strip(".").lower() for p in _clean_name(full_name).split() if p.strip(".")}


TITLE_WORDS = {"sen", "rep", "gov", "dr", "mr", "mrs", "ms", "senator", "governor", "representative"}


def _first_name_agrees(title: str, candidate_name: str) -> bool:
    """A last-name match is also a first-name match: "Sen. Dan Sullivan" fits "Dan S. Sullivan" and "Daniel J. Sullivan Jr.", "Lindsey Graham" does not fit
    "Darline Graham". A bare surname (no first name in the title) agrees with anyone."""
    words = [w.strip(".").lower() for w in _clean_name(title).split() if w.strip(".").lower() not in TITLE_WORDS]
    mine = [w.strip(".").lower() for w in _clean_name(candidate_name).split() if w.strip(".")]
    if len(words) < 2 or len(mine) < 2:
        return True
    return words[0][0] == mine[0][0] or len(set(words[:-1]) & set(mine[:-1])) > 0


def party_family(party: str | None) -> str:
    """Mirrors polling_service.party_family, extended with IND -- matches the frontend's partyColorFamily() in race_polling.js/map_app.js."""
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


def _get(path: str, **params) -> dict | None:
    """One GET against Kalshi's public API; None when unreachable or refused (never a guessed answer)."""
    try:
        resp = httpx.get(f"{BASE_URL}{path}", params=params or None, timeout=8.0)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _num(value) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def market_probability(market: dict) -> float | None:
    """The market-implied chance the market's candidate wins (0-1), or None when Kalshi gives no usable price."""
    if (market.get("status") or "").lower() in SETTLED_STATUSES:
        result = (market.get("result") or "").lower()
        if result == "yes":
            return 1.0
        if result == "no":
            return 0.0
    bid, ask = _num(market.get("yes_bid_dollars")), _num(market.get("yes_ask_dollars"))
    if bid is not None and ask is not None and ask > 0 and 0 <= ask - bid <= MAX_SPREAD:
        return round((bid + ask) / 2, 4)
    last = _num(market.get("last_price_dollars"))
    return last if last is not None and last > 0 else None


def market_volume(market: dict) -> float:
    return _num(market.get("volume_fp")) or 0.0


def _real_markets_with_prices(event: dict) -> list[tuple[dict, str, float]]:
    """Every market in `event` with real trading behind it, paired with its title (the candidate's name) and its probability."""
    out = []
    for market in event.get("markets") or []:
        if not market_volume(market):
            continue
        title = (market.get("yes_sub_title") or market.get("subtitle") or "").strip()
        if not title or COMBO_TITLE_RE.search(title):
            continue
        probability = market_probability(market)
        if probability is None:
            continue
        out.append((market, title, probability))
    return out


def match_markets_to_candidates(event: dict, candidates: list) -> list[tuple]:
    """Matches `event`'s real, single-candidate markets to `candidates` (a Race's Candidate rows). Two passes, in order of confidence:

    1. Last-name match against the market's title. When several of the race's candidates share that last name (Alaska 2026: "Dan S.
       Sullivan" and "Daniel J. Sullivan Jr.") each is scored by how many of the title's OTHER words their full name contains, and
       the match is accepted only when exactly one candidate strictly leads (and by more than the shared surname). Ambiguous: left
       unmatched, never guessed.
    2. For a market left over whose title is a bare party name and a candidate left over: matched only when EXACTLY ONE unmatched
       candidate is in that party family.

    Returns (candidate, title, probability, volume, market) tuples.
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
            candidate = group[0] if _first_name_agrees(name_part, group[0].name) else None
        elif group:
            title_tokens = _name_tokens(name_part)
            scored = sorted(group, key=lambda c: len(_name_tokens(c.name) & title_tokens), reverse=True)
            best = len(_name_tokens(scored[0].name) & title_tokens)
            runner_up = len(_name_tokens(scored[1].name) & title_tokens)
            if best > runner_up and best > 1:
                candidate = scored[0]
        if candidate is not None and candidate.id in unmatched_candidates:
            matched.append((candidate, title, probability, market_volume(market), market))
            del unmatched_candidates[candidate.id]
        else:
            leftover_markets.append((market, title, probability))

    for market, title, probability in leftover_markets:
        family = PARTY_TITLE_FAMILY.get(title.strip().lower())
        if family is None:
            continue
        family_candidates = [c for c in unmatched_candidates.values() if party_family(c.party) == family]
        if len(family_candidates) != 1:
            continue
        candidate = family_candidates[0]
        matched.append((candidate, title, probability, market_volume(market), market))
        del unmatched_candidates[candidate.id]

    return matched


def _historical_markets(event_ticker: str) -> list[dict]:
    """Markets of an event Kalshi settled before its live-data cutoff: those are served only by the /historical endpoints."""
    out: list[dict] = []
    cursor = ""
    for _ in range(5):
        params = {"event_ticker": event_ticker, "limit": 200}
        if cursor:
            params["cursor"] = cursor
        data = _get("/historical/markets", **params)
        if not data:
            break
        out += data.get("markets") or []
        cursor = data.get("cursor") or ""
        if not cursor:
            break
    return out


def fetch_event(event_ticker: str) -> dict | None:
    """The event and all its markets: {"event_ticker", "series_ticker", ..., "markets": [...]}."""
    data = _get(f"/events/{event_ticker}", with_nested_markets="true")
    if not data or not isinstance(data.get("event"), dict):
        return None
    event = dict(data["event"])
    event["markets"] = data.get("markets") or event.get("markets") or _historical_markets(event_ticker)
    return event


def event_url(event: dict) -> str:
    return f"{SITE_URL}/{(event.get('series_ticker') or '').lower()}"


def _candidate_photo(candidate) -> str | None:
    return getattr(candidate, "photo_url", None)


def _odds_payload(event: dict, rows: list[dict], election_type: str | None = None) -> dict:
    return {"available": True, "event_ticker": event.get("event_ticker"), "event_url": event_url(event), "election_type": election_type, "odds": rows}


def fetch_odds_for_race(db: Session, race: Race) -> dict | None:
    """Current Kalshi win-probability odds for each of this race's real candidates. None -- never a guessed number -- when the race has no
    Kalshi event yet, Kalshi is unreachable, or no market could be confidently matched to a real candidate."""
    mapping = db.get(KalshiMapping, race.id)
    if mapping is None:
        return None
    event = fetch_event(mapping.event_ticker)
    if event is None:
        return None
    matches = match_markets_to_candidates(event, list(race.candidates))
    if not matches:
        return None
    odds = [
        {
            "candidate_id": candidate.id,
            "candidate_name": candidate.name,
            "party": candidate.party,
            "photo_url": _candidate_photo(candidate),       # the picture every other page uses for this person
            "probability": probability,
            "volume": volume,
        }
        for candidate, _title, probability, volume, _market in matches
    ]
    odds.sort(key=lambda o: (o["photo_url"] is None, -o["probability"]))
    return _odds_payload(event, odds, race.election_type.value if race.election_type else None)


# ---- price history (Kalshi's daily candlesticks) ----

def _day_of(end_ts: int) -> str:
    """The calendar day (Eastern time, where Kalshi's daily candles end at midnight) a candle covers."""
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(end_ts - 1, tz=timezone.utc).astimezone(ZoneInfo("America/New_York")).date().isoformat()


def _candle_value(block: dict | None, name: str) -> float | None:
    """A candle field in either of Kalshi's spellings: "close_dollars" (live data) or "close" (historical data)."""
    block = block or {}
    value = _num(block.get(f"{name}_dollars"))
    return value if value is not None else _num(block.get(name))


def _candle_price(candle: dict) -> float | None:
    price = candle.get("price") or {}
    for key in ("close", "previous"):
        value = _candle_value(price, key)
        if value is not None:
            return value
    bid, ask = _candle_value(candle.get("yes_bid"), "close"), _candle_value(candle.get("yes_ask"), "close")
    if bid is not None and ask is not None and ask - bid <= MAX_SPREAD:
        return round((bid + ask) / 2, 4)
    return None


def market_history(series_ticker: str, market_ticker: str, start_ts: int, end_ts: int) -> list[tuple[str, float]]:
    """(day, probability) for each day of a market's daily candlesticks; [] when Kalshi has none or is unreachable. A market settled before Kalshi's
    live-data cutoff is read from the /historical endpoint."""
    params = {"start_ts": start_ts, "end_ts": end_ts, "period_interval": 1440}
    candles = ((_get(f"/series/{series_ticker}/markets/{market_ticker}/candlesticks", **params) or {}).get("candlesticks")
               or (_get(f"/historical/markets/{market_ticker}/candlesticks", **params) or {}).get("candlesticks") or [])
    out = []
    for candle in candles:
        price = _candle_price(candle)
        if price is not None and candle.get("end_period_ts"):
            out.append((_day_of(int(candle["end_period_ts"])), price))
    return out


def _history_payload(event: dict, listed: list[tuple[str, str | None, str]], election_date: str | None, start_date: str) -> dict | None:
    """listed: (name, party, market ticker) for each candidate whose price history is wanted."""
    start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    end_ts = int(datetime.now(timezone.utc).timestamp())
    series_ticker = event.get("series_ticker") or ""

    def _history(item: tuple) -> tuple:
        name, party, ticker = item
        return name, party, market_history(series_ticker, ticker, start_ts, end_ts)

    series = []
    points_by_date: dict[str, dict[str, float]] = {}
    with ThreadPoolExecutor(max_workers=max(len(listed), 1)) as pool:
        for name, party, history in pool.map(_history, listed):
            if len(history) < 2:
                continue
            series.append({"name": name, "party": party})
            for day, probability in history:
                if day < start_date:
                    continue
                points_by_date.setdefault(day, {})[name] = probability
    if not series or len(points_by_date) < 2:
        return None
    return {
        "available": True,
        "event_ticker": event.get("event_ticker"),
        "event_url": event_url(event),
        "election_date": election_date,
        "series": series,
        "points": [{"date": d, "values": points_by_date[d]} for d in sorted(points_by_date)],
    }


def fetch_odds_history_for_race(db: Session, race: Race, start_date: str = "2026-01-01") -> dict | None:
    """Daily Kalshi price series for each matched candidate (the "odds over time" chart); a candidate whose history call fails is left out."""
    mapping = db.get(KalshiMapping, race.id)
    if mapping is None:
        return None
    event = fetch_event(mapping.event_ticker)
    if event is None:
        return None
    matches = match_markets_to_candidates(event, list(race.candidates))
    if not matches:
        return None
    listed = [(candidate.name, candidate.party, market["ticker"]) for candidate, _t, _p, _v, market in matches]
    return _history_payload(event, listed, race.election_date.isoformat() if race.election_date else None, start_date)


# ---- elections with no Race rows (Brazil, The Gambia, France) ----

def _fold(text: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)).lower()


def _person_key(name: str) -> tuple[str, str]:
    """(first word, last word) without accents or suffixes: "Flávio Bolsonaro" and "Flavio Bolsonaro" agree, "Jair Bolsonaro" does not."""
    parts = _fold(name).replace(".", "").split()
    return (parts[0] if parts else "", last_name(" ".join(parts)))


def _fixed_matches(event_ticker: str, listed: dict[str, tuple]) -> tuple[dict, list[tuple[str, tuple, dict, float]]] | None:
    """(event, [(name, info, market, probability)]) for the markets whose candidate is in `listed` (last-name keyed), best first."""
    event = fetch_event(event_ticker)
    if event is None:
        return None
    by_person = {_person_key(name): (name, info) for name, info in listed.items()}
    out = []
    for market, title, probability in _real_markets_with_prices(event):
        found = by_person.get(_person_key(PARTY_SUFFIX_RE.sub("", title).strip()))
        if found is not None:
            out.append((found[0], found[1], market, probability))
    out.sort(key=lambda m: -m[3])
    return (event, out) if out else None


def _fixed_odds(event_ticker: str, listed: dict[str, tuple], limit: int | None = None) -> dict | None:
    got = _fixed_matches(event_ticker, listed)
    if got is None:
        return None
    event, markets = got
    markets = markets[:limit] if limit else markets
    return _odds_payload(event, [
        {"candidate_name": name, "party": info[0], "photo_url": info[1], "probability": probability, "volume": market_volume(market)}
        for name, info, market, probability in markets
    ])


def _fixed_odds_history(event_ticker: str, listed: dict[str, tuple], election_date: str, start_date: str, limit: int | None = None) -> dict | None:
    got = _fixed_matches(event_ticker, listed)
    if got is None:
        return None
    event, markets = got
    markets = markets[:limit] if limit else markets
    return _history_payload(event, [(name, info[0], market["ticker"]) for name, info, market, _p in markets], election_date, start_date)


# Brazil's 2026 presidency: the two finalists of the 25 October runoff, shown with the pictures the Brazil map and polls use.
BRAZIL_EVENT = "KXBRPRES-26"
BRAZIL_MARKETS = {
    "Luiz Inácio Lula da Silva": ("Workers' Party", "/static/images/brazil_candidates/lula_cut.png"),
    "Flávio Bolsonaro": ("Liberal Party", "/static/images/brazil_candidates/flavio_cut.png"),
}


def fetch_brazil_odds() -> dict | None:
    return _fixed_odds(BRAZIL_EVENT, BRAZIL_MARKETS)


def fetch_brazil_odds_history(start_date: str = "2026-01-01") -> dict | None:
    return _fixed_odds_history(BRAZIL_EVENT, BRAZIL_MARKETS, "2026-10-25", start_date)


# The Gambia's presidential election of 5 December 2026: the candidates on the final ballot.
GAMBIA_EVENT = "KXTHEGAMBIAPRES-26"


def _gambia_markets() -> dict[str, tuple]:
    from ingestion import gambia_candidates as roster
    from ingestion import portrait_manifest

    return {c["name"]: (c["party"], portrait_manifest.canonical_for(c["name"])) for c in roster.CANDIDATES}


def fetch_gambia_odds() -> dict | None:
    return _fixed_odds(GAMBIA_EVENT, _gambia_markets())


def fetch_gambia_odds_history(start_date: str = "2026-01-01") -> dict | None:
    return _fixed_odds_history(GAMBIA_EVENT, _gambia_markets(), "2026-12-05", start_date)


# France's 2027 presidential election: the declared candidates (ingestion/build_france_candidates.py) the event prices, best first.
FRANCE_EVENT = "KXFRENCHPRES-27"
FRANCE_MAX_CANDIDATES = 8


def _france_declared() -> dict[str, tuple]:
    """Declared candidates by name -> (party, photo); {} if the list is not built."""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "static" / "data" / "france_candidates.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {c["name"]: (c.get("party"), c.get("photo")) for c in data.get("candidates", [])}


def fetch_france_odds() -> dict | None:
    declared = _france_declared()
    return _fixed_odds(FRANCE_EVENT, declared, FRANCE_MAX_CANDIDATES) if declared else None


def fetch_france_odds_history(start_date: str = "2026-01-01") -> dict | None:
    declared = _france_declared()
    return _fixed_odds_history(FRANCE_EVENT, declared, "2027-04-18", start_date, FRANCE_MAX_CANDIDATES) if declared else None
