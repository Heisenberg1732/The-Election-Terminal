"""Finds which Kalshi event corresponds to each of this app's races that shows prediction-market odds, and records the stable event pointer as a
KalshiMapping row (app/models/election.py). The odds themselves are never stored here -- app/services/kalshi_service.py asks Kalshi live.

Kalshi's public API needs no key (https://api.elections.kalshi.com/trade-api/v2). Its events are grouped in series whose tickers follow a pattern:
  general Senate       KXSENATE<ST>  (a market per person)   SENATE<ST>  (a market per party)
  general Governor     KXGOV<ST>                              GOVPARTY<ST>
  Senate primary       KXSENATE<ST><D|R>   (the party's nominee)
  Governor primary     KXGOV<ST>NOM<D|R>
An event's ticker ends in the election year ("KXGOVCA-26").

Matching is deliberately conservative (CLAUDE.md: no fabricated data): an event is kept only when at least one of its traded markets matches one of
the race's actual Candidate rows by name (kalshi_service.match_markets_to_candidates); the event matching most candidates wins, then the one with the
most trading. A race that cannot be matched is left unmapped and its polling page says no market was found.

Which races: those that have real polling, plus every race that showed Polymarket odds until now (the old polymarket_mappings table, read only) --
this replaces that data, it adds no new kind of market.

Usage:
  python -m ingestion.match_kalshi_markets              # dry run
  python -m ingestion.match_kalshi_markets --commit     # write the matches (changes the database: run it again on the server after a publish)
  python -m ingestion.match_kalshi_markets --race-id 19 --commit
"""
from __future__ import annotations

import argparse
import re
import time
from datetime import datetime, timezone

from sqlalchemy import text

from app.db import SessionLocal, init_db
from app.models.election import KalshiMapping, OfficeType, Race, State
from app.services import polling_service
from app.services.local_places import LOCAL_PLACE_FIPS
from app.services.kalshi_service import _get, _historical_markets, match_markets_to_candidates, market_volume

YEAR_RE = re.compile(r"-2[67](?:$|[A-Z0-9])")        # a 2026 election is sometimes filed under the year its term starts ("GOVPARTYKS-27")
_SERIES_CACHE: dict[str, list[dict]] = {}


def series_candidates(abbr: str, office: OfficeType, general: bool, party: str | None, special: bool) -> list[str]:
    st = abbr.upper()
    if office == OfficeType.SENATE:
        if general:
            # the special-election series are always tried: the candidates decide which event is the race (Ohio and Florida's specials are not flagged special here)
            return [f"KXSENATE{st}", f"SENATE{st}", f"SENATEPARTY{st}", f"SENATEPARTY-{st}", f"SENATE{st}S", f"KXSENATE{st}S", f"SENATE{st}ES", f"KXSENATE{st}SPECIAL"]
        letter = {"DEM": "D", "REP": "R"}.get(party or "")
        return [f"KXSENATE{st}{letter}"] if letter else []
    if office == OfficeType.GOVERNOR:
        if general:
            return [f"KXGOV{st}", f"GOVPARTY{st}", f"GOVPARTY-{st}"]
        letter = {"DEM": "D", "REP": "R"}.get(party or "")
        return [f"KXGOV{st}NOM{letter}"] if letter else []
    return []


def events_of_series(series_ticker: str) -> list[dict]:
    """All 2026 events (with their markets) of a Kalshi series, newest data first; [] when the series does not exist."""
    if series_ticker not in _SERIES_CACHE:
        data = _get("/events", series_ticker=series_ticker, with_nested_markets="true", limit=50) or {}
        events = [e for e in data.get("events") or [] if YEAR_RE.search(e.get("event_ticker") or "")]
        for event in events:
            if not event.get("markets"):                   # settled before Kalshi's live-data cutoff: only the historical endpoint has them
                event["markets"] = _historical_markets(event["event_ticker"])
                time.sleep(0.12)
        _SERIES_CACHE[series_ticker] = events
        time.sleep(0.12)                                   # be polite to the public API
    return _SERIES_CACHE[series_ticker]


def find_event_for_race(db, race: Race) -> tuple[str, str] | None:
    """(event_ticker, series_ticker) or None. Prints its reasoning, since the result is meant to be reviewed."""
    office = race.office
    state = db.get(State, office.state_fips)
    if state is None:
        return None
    candidates = [c for c in race.candidates if not c.withdrawn]
    if not candidates:
        return None
    general = race.election_type.value == "GENERAL"
    names = series_candidates(state.abbr, office.type, general, race.party, bool(getattr(race, "is_special", False)))
    scored = []
    for series in names:
        for event in events_of_series(series):
            matched = match_markets_to_candidates(event, candidates)
            if matched:
                scored.append((len(matched), sum(market_volume(m) for m in event.get("markets") or []), event, matched))
    if not scored:
        print(f"  [race {race.id}] {state.abbr} {office.type.value} {race.election_type.value} {race.party or ''}: no Kalshi event (tried {names})")
        return None
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    count, _volume, event, matched = scored[0]
    print(f"  [race {race.id}] {state.abbr} {office.type.value} {race.election_type.value} {race.party or ''}: {event['event_ticker']} -- "
          + ", ".join(f"{c.name} -> {title}" for c, title, _p, _v, _m in matched))
    return event["event_ticker"], event.get("series_ticker") or event["event_ticker"].split("-")[0]


def races_to_match(db) -> list[Race]:
    ids = {rid for (rid,) in db.query(Race.id).join(Race.polls).distinct().all()}
    try:
        ids |= {rid for (rid,) in db.execute(text("select race_id from polymarket_mappings"))}     # the old table: read only
    except Exception:
        pass
    races = [db.get(Race, rid) for rid in sorted(ids)]
    # a city's mayor is filed under GOVERNOR too (app/services/local_places.py): it is no governor's race, so no governor market is looked for
    return [r for r in races if r is not None and r.office.type in (OfficeType.SENATE, OfficeType.GOVERNOR) and r.office.state_fips not in LOCAL_PLACE_FIPS]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--commit", action="store_true", help="Write matches to the database (default: dry run)")
    parser.add_argument("--race-id", type=int, default=None)
    args = parser.parse_args()
    init_db()
    with SessionLocal() as db:
        races = [r for r in [db.get(Race, args.race_id)] if r is not None] if args.race_id is not None else races_to_match(db)
        print(f"Checking {len(races)} race(s) for a Kalshi match...")
        matched = 0
        for race in races:
            found = find_event_for_race(db, race)
            if found is None:
                continue
            matched += 1
            if args.commit:
                existing = db.get(KalshiMapping, race.id)
                if existing:
                    existing.event_ticker, existing.series_ticker, existing.matched_at = found[0], found[1], datetime.now(timezone.utc)
                else:
                    db.add(KalshiMapping(race_id=race.id, event_ticker=found[0], series_ticker=found[1], matched_at=datetime.now(timezone.utc)))
        if args.commit:
            db.commit()
            print(f"Committed {matched} mapping(s).")
        else:
            print(f"Dry run: {matched} race(s) would be mapped. Re-run with --commit to write them.")


if __name__ == "__main__":
    main()
