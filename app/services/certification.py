"""Which elections have CERTIFIED results, and the check that finds out.

The final results posted are an election authority's own (owner, 2026-12-30). A U.S. race whose figures on screen are those official final ones is final
here at once (`official_races`), whether or not a certification has been recorded yet.

A certified election has no count left to show, so the maps drop the "Votes Left" shading and the count-progress blocks for it
(static/js/certified_results.js, which still keeps any block saying an area is not fully counted).

Two places hold the answer:
  * ingestion/certified_elections.json -- confirmations checked by hand, each with the page that shows it. U.S. primaries and specials held before
    `usPrimariesBefore` are certified by that one line (a general ballot cannot be printed before its primaries are certified).
  * data/certification_status.json -- what the running check has found since (it belongs to the server, like everything in data/).

The check (certification_updater.py runs `check_pass` every hour): each election has a fixed date on which its official results are expected --
a hand row under "expected" in the registry, else the date the Global Election Index gives for it (read the day after the election), else
FALLBACK_AFTER the election. From that date it is looked up every RECHECK until its certification is found, then never again: it is never given up.
`report` (/api/ops/certification, or `python -m app.services.certification`) lists every election held, its expected date and where it stands.
The watch list is not typed anywhere: it is every U.S. race date in the database (all election years) and every dated election in the calendar
catalogue, so an election added later is watched without touching this file.
The lookup is the Global Election Index (electionindex.org, CC BY 4.0), which records a final result only once it has seen the authority's own
publication; a U.S. state may be confirmed office by office. A country the index does not cover stays unconfirmed until a row is added by hand
or a results builder that reads an official declaration calls `record_certification`. Nothing is assumed from the passage of time.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.db import DATA_DIR, DEFAULT_ELECTION_YEAR
from app.models.election import Office, Race, ResultSnapshot, State
from app.services import election_calendar_service
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "ingestion" / "certified_elections.json"
STATUS_PATH = DATA_DIR / "certification_status.json"

FALLBACK_AFTER = timedelta(days=30)      # the expected date of an election nobody has published one for
RECHECK = timedelta(hours=24)
INDEX = "https://electionindex.org/v1/elections"
USER_AGENT = "election-terminal-sync/1.0"
REQUEST_SPACING_SECONDS = 3.0
MAX_REQUESTS_PER_PASS = 90
WATCH_FROM = date(2026, 1, 1)

# The index's race ids -> this program's office types.
INDEX_OFFICES = {"house": ("HOUSE", "HOUSE_SPECIAL"), "senate": ("SENATE", "SENATE_SPECIAL"), "governor": ("GOVERNOR", "LIEUTENANT_GOVERNOR")}

# The index asks by two-letter country code; the program's catalogue holds three-letter ones.
ISO2 = {
    "AGO": "AO", "AND": "AD", "ARG": "AR", "ARM": "AM", "AUS": "AU", "AUT": "AT", "ATG": "AG", "BDI": "BI", "BGR": "BG", "BLZ": "BZ", "BOL": "BO", "BRA": "BR", "BRB": "BB",
    "CAF": "CF", "CAN": "CA", "CHE": "CH", "CHL": "CL", "CMR": "CM", "COG": "CG", "COL": "CO", "CPV": "CV", "CRI": "CR", "CYP": "CY", "CZE": "CZ", "DEU": "DE",
    "DNK": "DK", "DOM": "DO", "DZA": "DZ", "ECU": "EC", "ESP": "ES", "EST": "EE", "FIN": "FI", "FJI": "FJ", "FRA": "FR", "FRO": "FO", "FSM": "FM", "GAB": "GA",
    "GBR": "GB", "GEO": "GE", "GHA": "GH", "GMB": "GM", "GRC": "GR", "GRD": "GD", "GRL": "GL", "GTM": "GT", "GUY": "GY", "HND": "HN", "HRV": "HR", "HTI": "HT",
    "HUN": "HU", "IDN": "ID", "IND": "IN", "IRL": "IE", "ISL": "IS", "ISR": "IL", "ITA": "IT", "JAM": "JM", "JOR": "JO", "JPN": "JP", "KAZ": "KZ", "KEN": "KE",
    "KGZ": "KG", "KIR": "KI", "KOR": "KR", "LBN": "LB", "LBR": "LR", "LBY": "LY", "LCA": "LC", "LIE": "LI", "LSO": "LS", "LTU": "LT", "LUX": "LU", "LVA": "LV",
    "MAR": "MA", "MCO": "MC", "MDA": "MD", "MDG": "MG", "MEX": "MX", "MHL": "MH", "MKD": "MK", "MLT": "MT", "MNE": "ME", "MNG": "MN", "MOZ": "MZ", "MRT": "MR",
    "MUS": "MU", "MWI": "MW", "MYS": "MY", "NAM": "NA", "NGA": "NG", "NIC": "NI", "NLD": "NL", "NOR": "NO", "NPL": "NP", "NRU": "NR", "NZL": "NZ", "PAK": "PK",
    "PAN": "PA", "PER": "PE", "PHL": "PH", "PLW": "PW", "PNG": "PG", "POL": "PL", "PRT": "PT", "PRY": "PY", "PSE": "PS", "ROU": "RO", "RUS": "RU", "RWA": "RW",
    "SEN": "SN", "SLB": "SB", "SLE": "SL", "SLV": "SV", "SMR": "SM", "SRB": "RS", "SSD": "SS", "SVK": "SK", "SVN": "SI", "SWE": "SE", "THA": "TH", "TON": "TO",
    "TUN": "TN", "TUR": "TR", "TUV": "TV", "TWN": "TW", "TZA": "TZ", "UGA": "UG", "UKR": "UA", "URY": "UY", "UZB": "UZ", "VEN": "VE", "VUT": "VU", "WSM": "WS",
    "XKX": "XK", "ZAF": "ZA", "ZMB": "ZM", "ZWE": "ZW",
}


class RateLimited(Exception):
    pass


def _read(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        logger.exception("%s could not be read", path)
        return {}


def load_registry(path: Path | None = None) -> dict:
    return _read(path or REGISTRY_PATH)


def load_status(path: Path | None = None) -> dict:
    status = _read(path or STATUS_PATH)
    status.setdefault("checks", {})
    status.setdefault("certified", {})
    return status


def country_keys(registry: dict, status: dict) -> set[str]:
    """"ISO3:YYYY-MM-DD" for every non-U.S. election confirmed certified."""
    found = {key for key in status.get("certified", {}) if not key.startswith("US-")}
    return {row["key"] for row in registry.get("countries", [])} | found


def us_certifications(registry: dict, status: dict) -> dict[tuple[str, str], frozenset[str] | None]:
    """{(state, date): office types confirmed, or None for every office}."""
    rows = [(row["state"], row["date"], row.get("offices")) for row in registry.get("us", [])]
    rows += [(key[3:5], key[6:], found.get("offices")) for key, found in status.get("certified", {}).items() if key.startswith("US-")]
    out: dict[tuple[str, str], frozenset[str] | None] = {}
    for state, day, offices in rows:
        key = (state, day)
        if offices is None or (key in out and out[key] is None):
            out[key] = None
        else:
            out[key] = (out.get(key) or frozenset()) | frozenset(offices)
    return out


def us_covers(registry: dict, certified: dict, state: str, day: date, office: str) -> bool:
    before = registry.get("usPrimariesBefore")
    if before and day < date.fromisoformat(before):
        return True
    key = (state, day.isoformat())
    return key in certified and (certified[key] is None or office in certified[key])


def _us_races(db: Session, *conditions):
    query = select(Race.id, State.abbr, Race.election_date, Office.type, Race.election_type).join(Office, Race.office_id == Office.id).join(State, Office.state_fips == State.fips)
    return db.execute(query.where(*conditions)).all()


def is_official_source(source: str | None) -> bool:
    """Certified figures come from election authorities, except those once copied from a Wikipedia result box (ingestion/apply_wikipedia_figures.py)."""
    return bool(source) and not source.startswith("Wikipedia")


# State feeds whose "final" mark is the authority's own certification flag, so their final rows are official without the certified basis.
# Alaska: is_final is the `certified` field of the Division of Elections' statewide.js (alaska_client), and nothing else marks a general-election row final.
OFFICIAL_WHEN_FINAL = ("AlaskaResultsProvider",)


def _certified_rows(db: Session, race_ids, *columns):
    return db.execute(select(ResultSnapshot.race_id, *columns).where(
        ResultSnapshot.race_id.in_(list(race_ids)), ResultSnapshot.county_fips.is_(None),
        or_(ResultSnapshot.reporting_basis == "certified", and_(ResultSnapshot.source_provider.in_(OFFICIAL_WHEN_FINAL), ResultSnapshot.is_final.is_(True))))
        .order_by(ResultSnapshot.timestamp, ResultSnapshot.id))


def official_races(db: Session, race_ids) -> set[int]:
    """The races whose posted statewide or districtwide figures are an election authority's final ones: every candidate's newest certified row is official."""
    newest = {(race_id, candidate): is_official_source(source)
              for race_id, candidate, source in _certified_rows(db, race_ids, ResultSnapshot.candidate_id, ResultSnapshot.source_provider)}
    return {race_id for race_id, _ in newest} - {race_id for (race_id, _), official in newest.items() if not official}


def has_official_figures(db: Session, race_id: int) -> bool:
    """True once any official final figure is stored for the race: nothing unofficial may be written over it."""
    return any(is_official_source(source) for _, source in _certified_rows(db, [race_id], ResultSnapshot.source_provider))


def _retired_measures() -> set[int]:
    """Ballot measures once listed twice and since retired: they never get figures, so they do not hold their office open."""
    from app.services.ballot_measure_calls import registry
    reviewed = registry()
    return {int(race_id) for race_id in {*reviewed.get("aliases", {}), *reviewed.get("excluded", {})}}


def _final_races(db: Session, rows, registry: dict, certified: dict) -> set[int]:
    official = official_races(db, [race_id for race_id, *_ in rows])
    return {race_id for race_id, state, day, office, _ in rows if race_id in official or us_covers(registry, certified, state, day, office.value)}


def _offices_all_final(rows, final: set[int], year: int) -> list[str]:
    """The offices of that November's general in which every race is final."""
    by_office: dict[str, bool] = {}
    retired = _retired_measures()
    for race_id, _, day, office, kind in rows:
        if kind.value == "GENERAL" and (day.year, day.month) == (year, 11) and race_id not in retired:
            by_office[office.value] = by_office.get(office.value, True) and race_id in final
    return sorted(office for office, done in by_office.items() if done)


def state_view(db: Session, fips: str, registry: dict, status: dict) -> dict:
    """What the U.S. map needs for one state: its final races, the offices final for the general, and whether its primaries are."""
    certified = us_certifications(registry, status)
    rows = _us_races(db, State.fips == fips)
    final = _final_races(db, rows, registry, certified)
    year = db.info.get("election_year", DEFAULT_ELECTION_YEAR)
    primaries = [(state, day, office.value) for _, state, day, office, kind in rows if kind.value == "PRIMARY" and day.year == year]
    return {"raceIds": sorted(final), "offices": _offices_all_final(rows, final, year),
            "primaries": bool(primaries) and all(us_covers(registry, certified, s, d, o) for s, d, o in primaries)}


def national_offices(db: Session, registry: dict, status: dict) -> list[str]:
    """The offices whose November general is final in every state that holds it."""
    year = db.info.get("election_year", DEFAULT_ELECTION_YEAR)
    rows = _us_races(db, Race.election_date >= date(year, 11, 1), Race.election_date <= date(year, 11, 30), Race.election_type == "GENERAL")
    return _offices_all_final(rows, _final_races(db, rows, registry, us_certifications(registry, status)), year)


def watch_list(db: Session, registry: dict) -> list[dict]:
    """Every election that should end up certified: U.S. (state, date) pairs from the database, other countries from the calendar catalogue."""
    before = date.fromisoformat(registry["usPrimariesBefore"]) if registry.get("usPrimariesBefore") else WATCH_FROM
    query = (select(State.abbr, Race.election_date, Office.type).join(Office, Race.office_id == Office.id).join(State, Office.state_fips == State.fips)
             .where(Race.election_date >= before).distinct().execution_options(all_election_years=True))
    us: dict[tuple[str, date], set[str]] = {}
    for state, day, office in db.execute(query).all():
        us.setdefault((state, day), set()).add(office.value)
    items = [{"key": f"US-{state}:{day.isoformat()}", "iso2": "US", "date": day, "state": state, "offices": offices} for (state, day), offices in us.items()]
    countries: dict[str, dict] = {}
    for event in election_calendar_service.catalogue(db)["events"]:
        iso3, day = event.get("iso3"), date.fromisoformat(event["date"])
        if iso3 and iso3 != "USA" and day >= WATCH_FROM:
            countries[f"{iso3}:{event['date']}"] = {"key": f"{iso3}:{event['date']}", "iso2": ISO2.get(iso3), "date": day}
    return sorted(items + list(countries.values()), key=lambda item: (item["date"], item["key"]))


def is_done(item: dict, registry: dict, status: dict) -> bool:
    if "state" not in item:
        return item["key"] in country_keys(registry, status)
    certified = us_certifications(registry, status)
    return all(us_covers(registry, certified, item["state"], item["date"], office) for office in item["offices"])


def expected_window(item: dict, registry: dict, status: dict) -> tuple[date, date, str]:
    """(the day official results are expected from, the day they are due by, who says so)."""
    hand = registry.get("expected", {}).get(item["key"])
    if hand:
        day = date.fromisoformat(hand["date"])
        return day, day, hand.get("source") or "entered by hand"
    published = status.get("checks", {}).get(item["key"], {}).get("expected")
    if published:
        return date.fromisoformat(published["from"]), date.fromisoformat(published["by"]), published.get("basis") or "Global Election Index"
    fallback = item["date"] + FALLBACK_AFTER
    return fallback, fallback, f"no date published: {FALLBACK_AFTER.days} days after the election"


def is_due(item: dict, status: dict, now: datetime, registry: dict | None = None) -> bool:
    """One look the day after the election, to read its expected date; then every RECHECK from that date on."""
    if now.date() <= item["date"]:
        return False
    check = status.get("checks", {}).get(item["key"], {})
    if "expected" not in check and not (registry or {}).get("expected", {}).get(item["key"]):
        return True
    last = check.get("lastChecked")
    if last and now - datetime.fromisoformat(last) < RECHECK:
        return False
    return now.date() >= expected_window(item, registry or {}, status)[0]


def expected_from(records: list[dict]) -> dict | None:
    """The window the index expects the final results in: the earliest start and the latest end over every race of the records."""
    starts, ends, basis = [], [], None
    for record in records:
        for race in record.get("races") or []:
            window = race.get("final_expected") or {}
            start, end = window.get("from") or window.get("by"), window.get("by") or window.get("from")
            try:
                starts.append(date.fromisoformat(str(start)[:10]))
                ends.append(date.fromisoformat(str(end)[:10]))
            except ValueError:
                continue
            basis = basis or window.get("basis")
    if not starts or not ends:
        return None
    return {"from": min(starts).isoformat(), "by": max(ends).isoformat(), "basis": f"Global Election Index: {basis}"[:200] if basis else "Global Election Index"}


def fetch_index(url: str, params: dict | None = None) -> dict:
    response = requests.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=30)
    if response.status_code == 429:
        raise RateLimited()
    response.raise_for_status()
    return response.json()


def _observed(record: dict) -> tuple[list[str], list[str], dict | None]:
    """(all race ids, those whose final result the index has seen, the latest such observation)."""
    races = record.get("races") or []
    seen = [r for r in races if (r.get("final_observed") or {}).get("at")]
    latest = max((r["final_observed"] for r in seen), key=lambda o: o["at"], default=None)
    return [r["id"] for r in races], [r["id"] for r in seen], latest


def judge(item: dict, records: list[dict]) -> dict | None:
    """The certification these index records show for the item, or None. A country needs every race of every record; a state may be confirmed office by office."""
    if not records:
        return None
    parts = [_observed(r) for r in records]
    complete = all(everything and len(seen) == len(everything) for everything, seen, _ in parts)
    latest = max((o for _, _, o in parts if o), key=lambda o: o["at"], default=None)
    if latest is None:
        return None
    found = {"certifiedOn": latest["at"][:10], "source": latest.get("source"), "via": "Global Election Index (electionindex.org)"}
    if "state" not in item:
        return found if complete else None
    if complete:
        return {**found, "offices": None}
    offices = sorted({office for _, seen, _ in parts for race in seen for office in INDEX_OFFICES.get(race, ())})
    return {**found, "offices": offices} if offices else None


def _matches(item: dict, listed: list[dict]) -> list[dict]:
    same_day = [e for e in listed if e.get("date") == item["date"].isoformat()]
    if "state" in item:
        return [e for e in same_day if e.get("subdivision") == f"US-{item['state']}"]
    national = [e for e in same_day if e.get("level") == "national"]
    return national or same_day


def reopen_final_checks(db: Session, state: str, day: date, certified_on: date, offices: list[str] | None) -> int:
    """A race whose one-time final check ran before the certification gets one more, so the map holds the certified figures (live_updater picks it up)."""
    races = db.execute(
        select(Race.id, Office.type).join(Office, Race.office_id == Office.id).join(State, Office.state_fips == State.fips)
        .where(State.abbr == state, Race.election_date == day, Race.final_check_completed_at < datetime.combine(certified_on, datetime.min.time()))
        .execution_options(all_election_years=True)
    ).all()
    ids = [race_id for race_id, office in races if offices is None or office.value in offices]
    if ids:
        db.execute(update(Race).where(Race.id.in_(ids)).values(final_check_completed_at=None).execution_options(synchronize_session=False))
        db.commit()
    return len(ids)


def check_pass(db: Session, now: datetime | None = None, *, fetch=fetch_index, pause=time.sleep, registry: dict | None = None, status_path: Path | None = None) -> list[str]:
    """Looks up every election that is due. Returns the keys newly found certified (or certified for more offices)."""
    now = now or datetime.now(timezone.utc)
    registry = load_registry() if registry is None else registry
    status_path = status_path or STATUS_PATH
    status = load_status(status_path)
    due = [item for item in watch_list(db, registry) if not is_done(item, registry, status) and is_due(item, status, now, registry)]
    due.sort(key=lambda item: status["checks"].get(item["key"], {}).get("lastChecked") or "")      # the longest unchecked first, so a long list is worked through
    requests_made, lists, found_keys = 0, {}, []

    def ask(url: str, params: dict | None = None) -> dict:
        nonlocal requests_made
        if requests_made >= MAX_REQUESTS_PER_PASS:
            raise RateLimited()
        if requests_made:
            pause(REQUEST_SPACING_SECONDS)
        requests_made += 1
        return fetch(url, params)

    for item in due:
        try:
            records = []
            if item["iso2"]:
                group = (item["iso2"], item["date"].isoformat())
                if group not in lists:
                    lists[group] = ask(INDEX, {"country": group[0], "from": group[1], "to": group[1]}).get("data") or []
                records = [ask(f"{INDEX}/{entry['id']}").get("data") or {} for entry in _matches(item, lists[group])]
        except RateLimited:
            break                                       # the rest wait for the next hour, still unmarked
        except (requests.RequestException, ValueError, KeyError):
            logger.warning("Certification of %s could not be looked up; trying again next pass", item["key"], exc_info=True)
            continue
        check = status["checks"].setdefault(item["key"], {"attempts": 0})
        check.update(lastChecked=now.isoformat(timespec="seconds"), attempts=check["attempts"] + 1, listed=len(records),
                     expected=expected_from(records) or check.get("expected"))
        found = judge(item, records)
        if found is None:
            continue
        previous = status["certified"].get(item["key"])
        if previous and previous.get("offices") == found.get("offices"):
            continue
        status["certified"][item["key"]] = {**found, "foundAt": now.isoformat(timespec="seconds")}
        found_keys.append(item["key"])
        logger.info("Certified results found for %s (%s)", item["key"], found.get("source"))
        if "state" in item:
            reopened = reopen_final_checks(db, item["state"], item["date"], date.fromisoformat(found["certifiedOn"]), found.get("offices"))
            if reopened:
                logger.info("%s: %d races will be read once more for their certified figures", item["key"], reopened)
    if due:
        status_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(status_path, status)
    return found_keys


def us_figures(db: Session, state: str, day: date) -> tuple[int, int]:
    """(races of a state's general election whose figures on screen are official final ones, races that have figures)."""
    from app.services.certified_results import race_facts, state_races
    held = [race.id for race in state_races(db, state, day) if race_facts(db, race) is not None]
    return len(official_races(db, held)) if held else 0, len(held)


def report(db: Session, registry: dict | None = None, status: dict | None = None, now: datetime | None = None, *,
           readers: dict | None = None, loads: dict | None = None) -> list[dict]:
    """Every election held so far: when its official results are expected, whether they are out, and what still needs a person."""
    from app.services import certified_results
    if readers is None:
        from ingestion.certified_readers import READERS as readers
    registry = load_registry() if registry is None else registry
    status = load_status() if status is None else status
    loads = _read(certified_results.STATUS_PATH) if loads is None else loads
    now = now or datetime.now(timezone.utc)
    before = registry.get("usPrimariesBefore")
    rows = []
    for item in watch_list(db, registry):
        if item["date"] >= now.date():
            continue
        if "state" in item and before and item["date"] < date.fromisoformat(before):
            continue
        start, due, basis = expected_window(item, registry, status)
        done = is_done(item, registry, status)
        check = status.get("checks", {}).get(item["key"], {})
        row = {"election": item["key"], "held": item["date"].isoformat(), "expectedFrom": start.isoformat(), "expectedBy": due.isoformat(),
               "basis": basis, "lastChecked": check.get("lastChecked"), "listedInIndex": bool(check.get("listed")),
               "status": "certified" if done else "overdue" if now.date() > due else "checking daily" if now.date() >= start else "not due yet"}
        if "state" in item:
            official, held = us_figures(db, item["state"], item["date"])
            if held:
                row["officialFigures"] = f"{official} of {held} races"
                if official == held:
                    row["status"] = "official figures posted"
                elif done:
                    row["status"] = "certified, figures missing"
                reader = readers.get(item["state"])
                if official < held:
                    load = loads.get(f"{item['date'].isoformat()}:{item['state']}", {})
                    if load.get("refused"):
                        row["needs"] = "its site refuses this server: load the official figures by hand"
                    elif reader is None or not reader.covers(item["date"]):
                        row["needs"] = "no automatic reader: load this state's official figures by hand"
                    elif load.get("waiting"):
                        row["needs"] = f"{len(load['waiting'])} waiting, e.g. {load['waiting'][0]}"[:220]
                    elif load.get("error") or load.get("note"):
                        row["needs"] = str(load.get("error") or load.get("note"))[:220]
        elif done and item["key"] not in {r["key"] for r in registry.get("countries", [])}:
            source = (status.get("certified", {}).get(item["key"]) or {}).get("source")
            row["needs"] = f"figures are not loaded by the check: compare what is posted with {source or 'the official results'}"
        if "needs" not in row and not done and not check.get("listed") and now.date() > due:
            row["needs"] = "the index does not list it: confirm by hand in ingestion/certified_elections.json"
        rows.append(row)
    return rows


def record_certification(key: str, certified_on: str, source: str, *, status_path: Path | None = None) -> None:
    """For a results builder that reads the authority's own declaration: note it ("ISO3:YYYY-MM-DD") so the check stops."""
    status_path = status_path or STATUS_PATH
    status = load_status(status_path)
    if key not in status["certified"]:
        status["certified"][key] = {"certifiedOn": certified_on, "source": source, "foundAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        status_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(status_path, status)


def main() -> None:
    from app.db import SessionLocal
    with SessionLocal() as db:
        for row in report(db):
            print(f"{row['status']:<15}{row['election']:<22}expected {row['expectedFrom']} to {row['expectedBy']}  "
                  f"{row.get('officialFigures', '')}  {row.get('needs', '')}".rstrip())


if __name__ == "__main__":
    main()
