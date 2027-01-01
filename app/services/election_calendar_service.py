"""A read-only catalogue of elections for the calendar (see improvements.txt, "ELECTIONS CALENDAR"): one normalised event list built from what the program already holds, never from a scraper.

Sources, each adapted without changing its own contract:
  * U.S. PollClose rows (election date + the source-local close time and IANA zone per state or split-zone region) -- the only place real poll-closing instants exist for the U.S. A row whose own
    note says the time is "assumed" is marked as assumed unless a dated verification
    record confirms the closing hour independently of the reporting-policy note.
  * The three world manifests (legislative, presidential, combined): official dates with a date status, no closing hours.
  * The country result files and the per-country election-date constants the map already carries: a civil date, plus an offset-aware poll close where the file has one (Israel).
Excluded by construction: hypothetical margin scenarios, polls, empty shells. An event with no exact date is reported separately as "date not confirmed", never placed on an invented day.

Dates are civil YYYY-MM-DD strings (never parsed as instants, so no timezone can move them); closing times are offset-aware UTC instants the browser formats in the viewer's own zone.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.election import PollClose, Race, State, Office
from app.services.calendar_service import without_empty_runoffs
from app.services.local_places import LOCAL_PLACE_FIPS

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "app" / "static" / "data"
FLAGS = ROOT / "app" / "static" / "images" / "flags"
MIN_YEAR, MAX_YEAR = 2000, 2100

# Country result files that carry an election date (and, for Israel, the scheduled close): (file, country, flag, title).
RESULT_FILES = [
    ("angola_election_results.json", "Angola", "angola.svg", "General Election"),
    ("antigua_election_results.json", "Antigua and Barbuda", "antigua.svg", "House of Representatives Election"),
    ("brazil_election_results.json", "Brazil", "brazil.svg", "Presidential Election, First Round"),
    ("bulgaria_president_results.json", "Bulgaria", "bulgaria.svg", "Presidential Election, First Round"),
    ("gambia_presidential_results.json", "The Gambia", "gambia.svg", "Presidential Election"),
    ("israel_election_results.json", "Israel", "israel.svg", "Knesset Election"),
    ("kazakhstan_election_results.json", "Kazakhstan", "kazakhstan.svg", "Kurultai Election"),
    ("morocco_election_results.json", "Morocco", "morocco.svg", "House of Representatives Election"),
    ("nigeria_election_results.json", "Nigeria", "nigeria.svg", "General Election"),
    ("nz_election_results.json", "New Zealand", "new_zealand.svg", "General Election"),
    ("serbia_election_results.json", "Serbia", "serbia.svg", "Parliamentary Election"),
    ("serbia_presidential_results.json", "Serbia", "serbia.svg", "Presidential Election"),
    ("quebec_election_results.json", "Quebec, Canada", "canada_provinces/quebec.svg", "Provincial General Election"),
]
# Election dates the map's own script holds as constants (read from it, not re-typed): (constant, country, flag, title).
JS_CONSTANTS = [
    ("SCOTLAND_ELECTION_DATE", "Scotland", "uk.svg", "Scottish Parliament Election"),
    ("SENEDD_ELECTION_DATE", "Wales", "uk.svg", "Senedd Election"),
    ("BRAZIL_ELECTION_DATE", "Brazil", "brazil.svg", "Presidential Election, First Round"),
    ("ELSALVADOR_ELECTION_DATE", "El Salvador", "elsalvador.svg", "Presidential and Legislative Elections"),
    ("SPAIN_ELECTION_DATE", "Spain", "spain.svg?v=2", "General Election"),
    ("HUNGARY_ELECTION_DATE", "Hungary", "hungary.svg", "Parliamentary Election"),
    ("THAILAND_ELECTION_DATE", "Thailand", "thailand.svg", "General Election"),
    ("NEPAL_ELECTION_DATE", "Nepal", "nepal.svg", "House of Representatives Election"),
    ("MALTA_ELECTION_DATE", "Malta", "malta.svg", "General Election"),
    ("DENMARK_ELECTION_DATE", "Denmark", "denmark.svg", "Folketing Election"),
    ("FAROE_ELECTION_DATE", "Faroe Islands", "faroe.svg", "Løgting Election"),
    ("JAPAN_ELECTION_DATE", "Japan", "japan.svg", "House of Representatives Election"),
    ("ICELAND_ELECTION_DATE", "Iceland", "iceland.svg", "Althing Election"),
    ("BARBADOS_ELECTION_DATE", "Barbados", "barbados.svg", "General Election"),
    ("SWEDEN_ELECTION_DATE", "Sweden", "sweden.svg", "Riksdag Election"),
    ("CANADA_BC_ELECTION_DATE_2026", "British Columbia, Canada", "canada_provinces/british_columbia.svg", "Provincial General Election"),
    ("CANADA_REFERENDUM_DATE_2026", "Alberta, Canada", "canada_provinces/alberta.svg", "Provincial Referendum"),
    ("BRAZIL_ROUND2_DATE", "Brazil", "brazil.svg", "Presidential Election, Runoff"),
    ("BULGARIA_PRESIDENTIAL_DATE", "Bulgaria", "bulgaria.svg", "Presidential Election, First Round"),
    ("BULGARIA_RUNOFF_DATE", "Bulgaria", "bulgaria.svg", "Presidential Election, Runoff"),
]
# Election dates the map script keeps in an object ({key: date}): (constant, {key: (country, flag, title)}).
JS_DATE_OBJECTS = [
    ("FRANCE_ELECTION_DATES", {"round1": ("France", "france.svg", "Presidential Election, First Round"), "round2": ("France", "france.svg", "Presidential Election, Runoff (if needed)")}),
    ("GERMANY_STATE_ELECTION_DATES_2026", {"DE1": ("Baden-Württemberg, Germany", "german_states/baden_wurttemberg.svg", "State Election"), "DEB": ("Rhineland-Palatinate, Germany", "german_states/rheinland_pfalz.svg", "State Election"),
                                           "DEE": ("Saxony-Anhalt, Germany", "german_states/sachsen_anhalt.svg", "State Election"), "DE3": ("Berlin, Germany", "german_states/berlin.svg", "State Election"),
                                           "DE8": ("Mecklenburg-Vorpommern, Germany", "german_states/mecklenburg_vorpommern.svg", "State Election")}),
    ("GERMANY_STATE_ELECTION_DATES_2027", {"DEF": ("Schleswig-Holstein, Germany", "german_states/schleswig_holstein.svg", "State Election"), "DEC": ("Saarland, Germany", "german_states/saarland.svg", "State Election"),
                                           "DEA": ("North Rhine-Westphalia, Germany", "german_states/nordrhein_westfalen.svg", "State Election"), "DE5": ("Bremen, Germany", "german_states/bremen.svg", "State Election"),
                                           "DE9": ("Lower Saxony, Germany", "german_states/niedersachsen.svg", "State Election")}),
    ("AUSTRALIA_STATE_ELECTION_DATES_2027", {"NSW": ("New South Wales, Australia", "australia_states/new_south_wales.svg", "State Election")}),
]
# The country (ISO3) whose map a calendar entry leads to, by the name used above (a province or state leads to its country's map).
COUNTRY_ISO3 = {
    "Angola": "AGO", "Nigeria": "NGA", "Israel": "ISR", "Brazil": "BRA", "Bulgaria": "BGR", "Serbia": "SRB", "Antigua and Barbuda": "ATG", "Kazakhstan": "KAZ", "Morocco": "MAR", "New Zealand": "NZL",
    "Scotland": "GBR", "Wales": "GBR", "El Salvador": "SLV", "Spain": "ESP", "Hungary": "HUN", "Thailand": "THA", "Nepal": "NPL", "Malta": "MLT", "Denmark": "DNK", "Faroe Islands": "FRO", "Japan": "JPN",
    "Iceland": "ISL", "Barbados": "BRB", "The Gambia": "GMB", "Sweden": "SWE", "France": "FRA", "United States": "USA",
}


def _flag(name: str | None) -> str | None:
    return name if name and (FLAGS / name).exists() else None          # a missing flag falls back to text in the browser


def _civil(value) -> str | None:
    """A civil date string (YYYY-MM-DD) from an ISO date or 'Month D, YYYY' / 'D Month YYYY' text; None for anything else (never a guess)."""
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return None
    for pattern in ("%B %d, %Y", "%d %B %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return None


def _instant(day: date, local: time, zone: str) -> str | None:
    """The offset-aware UTC instant of a source-local date + time + IANA zone; None for an unknown zone or a nonexistent local time (a metadata exception, never a guessed offset)."""
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    naive = datetime.combine(day, local.replace(tzinfo=None))
    aware = naive.replace(tzinfo=tz)
    if aware.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != naive:
        return None                                                      # the local time does not exist (spring-forward gap)
    return aware.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _us_events(db: Session) -> list[dict]:
    states = {s.fips: s for s in db.scalars(select(State))}
    by_date: dict[date, list[PollClose]] = defaultdict(list)
    for row in db.scalars(select(PollClose).order_by(PollClose.election_date)):
        if row.state_fips not in LOCAL_PLACE_FIPS:                     # a city's own election is not one of the state dates listed here
            by_date[row.election_date].append(row)
    kinds: dict[tuple[date, str], set[str]] = defaultdict(set)
    stmt = select(Race.election_date, Office.state_fips, Race.election_type).join(Office, Race.office_id == Office.id).execution_options(all_election_years=True)
    for race_date, fips, etype in db.execute(stmt):
        if race_date in by_date and fips:
            kinds[(race_date, fips)].add(etype.value if hasattr(etype, "value") else str(etype))
    events = []
    for day, rows in by_date.items():
        fips_here = sorted({r.state_fips for r in rows})
        types = set().union(*(kinds.get((day, f), set()) for f in fips_here)) if fips_here else set()
        runoff = any("runoff" in (r.notes or "").lower() for r in rows)
        kind = "Primary Runoff Elections" if runoff and types == {"PRIMARY"} else "Runoff Elections" if runoff else "General Election" if types == {"GENERAL"} else "Primary Elections" if types == {"PRIMARY"} else "Elections"
        abbrs = [states[f].abbr for f in fips_here if f in states]
        title = f"U.S. {kind}" + (f" ({', '.join(abbrs)})" if len(abbrs) <= 3 else f" ({len(abbrs)} states)")
        closes = []
        for r in sorted(rows, key=lambda r: (states[r.state_fips].name if r.state_fips in states else "", r.local_close_time)):
            instant = _instant(day, r.local_close_time, r.timezone)
            label = states[r.state_fips].name if r.state_fips in states else r.state_fips
            closes.append({"stateAbbr": states[r.state_fips].abbr if r.state_fips in states else None,
                           "region": f"{label} ({r.region_label})" if r.region_label else label, "utc": instant, "sourceLocal": f"{r.local_close_time.strftime('%H:%M')} {r.timezone}",
                           "basis": "assumed" if r.notes and "assum" in r.notes.lower() else "sourced", "note": (r.notes or "")[:240] or None})
        events.append({"id": f"us-{day.isoformat()}", "country": "United States", "flag": _flag("us.svg"), "title": title, "date": day.isoformat(), "status": "scheduled",
                       "closes": closes, "source": "poll_closes (state officials / The Green Papers, per row)"})
    return events


def _local_closes(db: Session) -> list[dict]:
    """The city elections' poll closings. The calendar's U.S. events leave cities out, but the world map counts them: they are polls in the country. A city runoff with nobody in it is not held."""
    races: dict[str, list[Race]] = defaultdict(list)
    stmt = (select(Race, Office.state_fips).join(Office, Race.office_id == Office.id).where(Office.state_fips.in_(LOCAL_PLACE_FIPS))
            .options(selectinload(Race.candidates), joinedload(Race.office)).execution_options(all_election_years=True))
    for race, fips in db.execute(stmt):
        races[fips].append(race)
    held = {(fips, race.election_date) for fips, rows in races.items() for race in without_empty_runoffs(rows)}
    return [{"date": row.election_date.isoformat(), "utc": _instant(row.election_date, row.local_close_time, row.timezone)}
            for row in db.scalars(select(PollClose).where(PollClose.state_fips.in_(LOCAL_PLACE_FIPS))) if (row.state_fips, row.election_date) in held]


def _manifest_events() -> tuple[list[dict], list[dict]]:
    dated, undated = [], []

    def add(country, flag, title, day, status, note, key, iso3=None):
        civil = _civil(day)
        entry = {"id": key, "iso3": iso3, "country": country, "flag": _flag(flag), "title": title, "date": civil, "status": status or "unconfirmed", "closes": [], "note": note or None,
                 "source": "world manifest"}
        (dated if civil else undated).append(entry)

    for event in (_read_json(DATA / "legislative_manifest.json") or {}).get("events", []):
        add(event.get("country"), event.get("flag"), event.get("title") or "Legislative Election", event.get("date"), event.get("dateStatus"), event.get("dateNote"), f"leg-{event.get('eventId')}", event.get("iso3"))
    for event in (_read_json(DATA / "presidential_manifest.json") or {}).get("events", []):
        for rnd in event.get("rounds", []):
            add(event.get("country"), event.get("flag"), f"{event.get('title') or 'Presidential Election'}, {rnd.get('label')}", rnd.get("date"), rnd.get("dateStatus"), rnd.get("dateNote"),
                f"pres-{event.get('eventId')}-{rnd.get('id')}", event.get("iso3"))
    for event in (_read_json(DATA / "combined_manifest.json") or {}).get("events", []):
        days: dict = {}
        for office in event.get("offices", []):  # offices voting on one day are one calendar entry that names them all
            days.setdefault(office.get("date"), []).append(office)
        for civil, offices in days.items():
            first = offices[0]
            add(event.get("country"), event.get("flag"), _joint_title([o.get("title") or "Election" for o in offices]), civil, first.get("dateStatus"), first.get("dateNote"), f"comb-{event.get('key')}-{first.get('title')}", event.get("iso3"))
    # A result file for an election with no date yet is listed with the other undated elections, with its own note.
    for file, country, flag, title in RESULT_FILES:
        data = _read_json(DATA / file)
        if isinstance(data, dict) and data.get("dateNote") and not (data.get("electionDate") or data.get("date")):
            add(country, flag, title, None, "expected", data["dateNote"], f"file-{file}", COUNTRY_ISO3.get(country))
            due = re.search(r"20\d{2}", data["dateNote"])              # its map opens in the year it is due
            if due:
                undated[-1]["linkYear"] = int(due.group())
    return dated, undated


def _result_file_events() -> list[dict]:
    events = []
    for file, country, flag, title in RESULT_FILES:
        data = _read_json(DATA / file)
        if not isinstance(data, dict):
            continue
        civil = _civil(data.get("electionDate") or data.get("date"))
        if not civil:
            continue
        closes = []
        polls_close = data.get("pollsClose")
        if polls_close:
            try:
                instant = datetime.fromisoformat(polls_close)
                if instant.tzinfo is not None:
                    closes.append({"region": country, "utc": instant.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), "sourceLocal": polls_close, "basis": "sourced", "note": None})
            except ValueError:
                pass
        events.append({"id": f"file-{file}", "country": country, "flag": _flag(flag), "title": title, "date": civil, "status": "scheduled", "closes": closes, "source": file})
    return events


def _js_constant_events() -> list[dict]:
    try:
        script = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    except OSError:
        return []
    events = []
    for const, country, flag, title in JS_CONSTANTS:
        match = re.search(rf'^const {const}\s*=\s*"([^"]+)"', script, re.M)
        civil = _civil(match.group(1)) if match else None
        if civil:
            events.append({"id": f"js-{const}", "country": country, "flag": _flag(flag), "title": title, "date": civil, "status": "scheduled", "closes": [], "source": "map_app.js election-date constant"})
    for const, entries in JS_DATE_OBJECTS:
        match = re.search(rf"^const {const}\s*=\s*\{{(.*?)\}};", script, re.M | re.S)
        if not match:
            continue
        for k, text in re.findall(r'(\w+)\s*:\s*"([^"]+)"', match.group(1)):
            civil = _civil(text)
            if civil and k in entries:
                country, flag, title = entries[k]
                events.append({"id": f"js-{const}-{k}", "country": country, "flag": _flag(flag), "title": title, "date": civil, "status": "scheduled", "closes": [], "source": "map_app.js election-date constant"})
    return events


def _joint_title(titles: list[str]) -> str:
    """"Presidential Election" and "Senate Election" -> "Presidential and Senate Elections"."""
    if len(titles) == 1:
        return titles[0]
    names = [t.removesuffix(" Election") for t in titles]
    return f"{', '.join(names[:-1])} and {names[-1]} Elections"


def _dedupe(events: list[dict]) -> list[dict]:
    """The same election appearing in several sources (same country and civil date) is kept once; the entry carrying sourced closing times wins. U.S. events are already one per date."""
    chosen: dict[tuple, dict] = {}
    for event in events:
        key = (event["country"], event["date"], event["id"] if event["country"] == "United States" else "")
        existing = chosen.get(key)
        if existing is None or (event["closes"] and not existing["closes"]):
            chosen[key] = event
    return list(chosen.values())


def _verified_closes(day: str, rows: list[dict], checked: str) -> list[dict]:
    """Convert reviewed local hours using the election date, including local windows. A row's own "date" wins where that place votes on another day (France's Americas
    and Polynesia vote on the Saturday).

    No hour or timezone is inferred when an authority has not published one.
    """
    closes = []
    for row in rows:
        local = time.fromisoformat(row["close"])
        voted = date.fromisoformat(row.get("date", day))
        instant = _instant(voted, local, row["timezone"])
        end = row.get("closeEnd")
        closes.append({"region": row["region"], "utc": instant,
                       "utcEnd": _instant(voted, time.fromisoformat(end), row["timezone"]) if end else None,
                       "sourceLocal": f"{row['close']} {row['timezone']}",
                       "basis": row.get("basis", "confirmed"), "note": row.get("note"),
                       "sourceUrls": row["sources"], "verifiedOn": checked})
    return closes


def _apply_polling_verification(events: list[dict], undated: list[dict]) -> list[dict]:
    """Apply the sourced calendar review without changing maps or live-call schedules."""
    review = _read_json(DATA / "election_calendar_verified_2026.json") or {}
    checked = review.get("checkedOn")
    world = {(r["country"], r["date"]): r for r in review.get("events", [])}
    us_review = review.get("us", {})
    us_rows = {(r["stateAbbr"], r["expectedLocal"]): r for r in us_review.get("rows", [])}
    result = []
    for event in events:
        reviewed = world.get((event["country"], event["date"]))
        if reviewed:
            row_checked=reviewed.get('verifiedOn',checked)
            event.update({"note": reviewed["note"], "source": reviewed["sources"][0],
                          "sourceUrls": reviewed["sources"], "verifiedOn": row_checked})
            if reviewed.get("dateStatus") == "unconfirmed":
                # A map's placeholder date is not an official election-day announcement.
                undated.append({**event, "date": None, "status": "date unconfirmed", "closes": []})
                continue
            event["closes"] = _verified_closes(event["date"], reviewed.get("closes", []), row_checked)
        if event["country"] == "United States" and event["date"] == us_review.get("date"):
            for close in event["closes"]:
                row = us_rows.get((close.get("stateAbbr"), close["sourceLocal"]))
                if row:
                    # Matching the reviewed clock AND zone avoids blessing a later data edit.
                    verified = _verified_closes(event["date"], [row], checked)[0]
                    close.update(verified)
                else:
                    close.update({"basis": "unconfirmed", "note": "This closing time differs from the reviewed schedule."})
            event["note"] = us_review["note"]
            event["sourceUrls"] = us_review["sources"]
            event["verifiedOn"] = checked
            if "(51 states)" in event["title"]:
                event["title"] = event["title"].replace("(51 states)", "(50 states and D.C.)")
        result.append(event)
    for extra in review.get("additionalEvents", []):
        result.append({**extra, "flag": _flag(extra.get("flag")), "status": extra.get("status", "scheduled"),
                       "closes": _verified_closes(extra["date"], extra["closes"], checked),
                       "source": extra["sources"][0], "sourceUrls": extra["sources"], "verifiedOn": extra.get("verifiedOn", checked)})
    return result


def _iso3_for(event: dict) -> str | None:
    base = event["country"].split(",")[0].strip()
    if event["country"].endswith(", Canada"):
        return "CAN"
    if event["country"].endswith(", Germany"):
        return "DEU"
    if event["country"].endswith(", Australia"):
        return "AUS"
    return event.get("iso3") or COUNTRY_ISO3.get(base) or COUNTRY_ISO3.get(event["country"])


def _with_links(events: list[dict]) -> list[dict]:
    """Where the election's map is: the U.S. leads to the national map, every other event to its country's map (a province or state to its country's, in that election's year). An event whose country has no
    registered map gets no link; the browser also checks the link against the maps it actually offers."""
    for event in events:
        iso3 = _iso3_for(event)
        event["iso3"] = iso3
        due = event.pop("linkYear", None)
        year = int(event["date"][:4]) if event.get("date") else due
        event["link"] = None if not iso3 else (f"/?country={iso3}&year={year}" if year and year >= 2027 else f"/?country={iso3}")
    return events


# ---- the world map's colours: when each country's polls close -------------------------------------------------
# The world map is coloured by poll closing alone, never by results (world_year.js). Where nobody has published a closing hour, the polls count as open until election day has ended
# in the country's westernmost zone below (anywhere on earth for a country not listed): a country can turn green late, never early. These are NOT closing times: they are never written
# into an event's `closes`, so the calendar shows no hour that no source gives.
WORLD_DAY_END_ZONES = {
    "AGO": "Africa/Luanda", "ARG": "America/Argentina/Buenos_Aires", "AUS": "Australia/Perth", "BDI": "Africa/Bujumbura", "CAN": "America/Vancouver", "CHE": "Europe/Zurich",
    "DEU": "Europe/Berlin", "EST": "Europe/Tallinn", "FIN": "Europe/Helsinki", "FRA": "Europe/Paris", "KEN": "Africa/Nairobi", "KGZ": "Asia/Bishkek", "MEX": "America/Tijuana",
    "MNG": "Asia/Hovd", "NGA": "Africa/Lagos", "PSE": "Asia/Hebron", "SLV": "America/El_Salvador", "SSD": "Africa/Juba", "SVK": "Europe/Bratislava", "USA": "Pacific/Honolulu",
}


def world_poll_closes(cat: dict) -> dict:
    """{year: {iso3: {"first", "last", "open"}}} from a catalogue: the first and the last poll closing of the country's elections dated in that year. `open` marks an election of that year that is
    still without a date, so the year is not over; a runoff nobody has dated does not count, since it may never be held."""
    years: dict[str, dict] = {}
    local = [{"iso3": "USA", "date": c["date"], "closes": [c]} for c in cat.get("localCloses", [])]
    for event in cat["events"] + local:
        iso3, day = event.get("iso3"), event.get("date")
        if not iso3 or not day:
            continue
        instants = [(c["utc"], c.get("utcEnd") or c["utc"]) for c in event.get("closes", []) if c.get("utc")]
        if not instants:
            zone = WORLD_DAY_END_ZONES.get(iso3, "Etc/GMT+12")
            end = _instant(date.fromordinal(date.fromisoformat(day).toordinal() + 1), time(0, 0), zone)
            instants = [(end, end)]
        row = years.setdefault(day[:4], {}).setdefault(iso3, {"first": None, "last": None, "open": False})
        first, last = min(a for a, _ in instants), max(b for _, b in instants)
        row["first"] = first if row["first"] is None else min(row["first"], first)
        row["last"] = last if row["last"] is None else max(row["last"], last)
    for event in cat["undated"]:
        due = re.search(r"year=(\d{4})", event.get("link") or "")
        if due and not re.search(r"run-?off|second round", event.get("title") or "", re.I):
            row = years.get(due.group(1), {}).get(event.get("iso3"))
            if row:
                row["open"] = True
    return years


def source_stamp() -> tuple:
    """When each file the catalogue reads last changed: a catalogue built earlier is stale once one has."""
    files = [DATA / name for name, *_ in RESULT_FILES]
    files += [DATA / name for name in ("legislative_manifest.json", "presidential_manifest.json", "combined_manifest.json", "election_calendar_verified_2026.json")]
    files.append(ROOT / "app" / "static" / "js" / "map_app.js")
    return tuple(path.stat().st_mtime_ns if path.exists() else 0 for path in files)


def catalogue(db: Session) -> dict:
    """Every dated event plus the undated ones; the caller slices by month."""
    manifest_dated, undated = _manifest_events()
    events = _dedupe(_us_events(db) + _result_file_events() + _js_constant_events() + manifest_dated)
    events = _dedupe(_apply_polling_verification(events, undated))
    events.sort(key=lambda e: (e["date"], e["country"], e["title"]))
    return {"events": _with_links(events), "undated": _with_links([{**u, "date": None} for u in undated]), "localCloses": _local_closes(db)}


def month_view(db: Session, year: int, month: int, built: dict | None = None) -> dict:
    """The events whose civil date falls in the month, plus the visible adjacent-day padding, and the undated events of that year. Bounds are validated here."""
    if not (MIN_YEAR <= year <= MAX_YEAR and 1 <= month <= 12):
        raise ValueError("year or month out of range")
    first = date(year, month, 1)
    start = date.fromordinal(first.toordinal() - 7)
    nxt = date(year + (month == 12), (month % 12) + 1, 1)
    end = date.fromordinal(nxt.toordinal() + 7)
    cat = built or catalogue(db)
    events = [e for e in cat["events"] if start.isoformat() <= e["date"] < end.isoformat()]
    return {"year": year, "month": month, "events": events, "undated": cat["undated"],
            "coverage": "Elections the program already holds dates for; a day with no entry does not mean no election anywhere. Poll-closing times appear only where a source gives one."}
