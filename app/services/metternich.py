"""Metternich's read-only command resolver.

Natural-language shortcuts resolve to existing UI routes/controls. No LLM key,
shell execution, external lookup, vote writes, invented figures or arbitrary URL
execution. Ambiguous races return choices. This is navigation, not a chatbot.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlencode

from sqlalchemy.orm import Session, joinedload

from app.models.election import ElectionType, Office, OfficeType, Race, State
from app.services.election_calendar_service import COUNTRY_ISO3

DATA = Path(__file__).resolve().parents[1] / "static/data"
WAKE_PREFIX = r"^\s*(?:(?:hey|hello|ok(?:ay)?)[\s,]+)?(?:m[ae]tt?[\s-]*er[\s-]*ni(?:ch|ck|c|k)|assistant)\b[\s,.:;!?-]*"
HELP = (
    "I can open election results, polls, poll grades, country maps, state legislative districts, "
    "early voting, registration and margin maps. I can also change map shading, switch to the 3D population map, "
    "zoom, open the calendar and operate visible buttons. Try: show the 2026 Senate results for South Carolina."
    " I can also answer general questions and discuss previous results after you connect your Anthropic API account."
)
OFFICES = (
    (r"state senate|upper (?:house|chamber)", "STATE_LEG_UPPER", "state senate"),
    (r"state (?:house|assembly)|lower (?:house|chamber)", "STATE_LEG_LOWER", "state house"),
    (r"state legislative|state legislature|legislative elections", "STATE_LEGISLATIVE", "state legislature"),
    (r"lieutenant governor|lt governor", "LIEUTENANT_GOVERNOR", "lieutenant governor"),
    (r"attorney general", "ATTORNEY_GENERAL", "attorney general"),
    (r"secretary of state", "SECRETARY_OF_STATE", "secretary of state"),
    (r"ballot measures?|referendums?|propositions?", "BALLOT_MEASURE", "ballot measures"),
    (r"governors?|governorships?", "GOVERNOR", "governor"),
    (r"senate|senators?", "SENATE", "Senate"),
    (r"house(?: of representatives)?|congressional", "HOUSE", "House"),
)
COUNTRY_ALIASES = {
    "USA": ["united states", "united states of america", "u s", "usa", "america", "american"],
    "GBR": ["united kingdom", "britain", "uk", "u k", "british"],
    "NZL": ["new zealand", "nz"], "ARE": ["united arab emirates", "uae"],
    "CAN": ["canadian"], "DEU": ["german"], "AUS": ["australian"],
    "FRA": ["french"], "JPN": ["japanese"], "DNK": ["danish"],
    "ISR": ["israeli"], "BRA": ["brazilian"], "PER": ["peruvian"],
    "COL": ["colombian"], "MEX": ["mexican"], "BGR": ["bulgarian"],
    "ESP": ["spanish", "espana"], "GMB": ["gambian", "gambia"], "AGO": ["angolan"], "NGA": ["nigerian"],
}
NUMBERS = {
    w: str(i)
    for i, w in enumerate(
        (
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        )
    )
}


def normalized(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def contains(text, phrase):
    return bool(re.search(r"\b" + re.escape(normalized(phrase)) + r"\b", text))


def reply(message, action=None, choices=None):
    return dict(name="Metternich", message=message, action=action, choices=choices or [])


def nav(path, message):
    return reply(message, dict(kind="navigate", path=path))


@lru_cache(maxsize=4)
def _registered_country_years(source_path: str, modified_ns: int):
    # Reuse the bespoke maps' literal year registrations alongside the JSON
    # manifests. Cache by source version: do not rescan the large map on commands.
    source = Path(source_path).read_text(encoding="utf-8")
    found = re.findall(r'registerWorldYearCountry\(\s*(20\d{2})\s*,\s*["\']([A-Z]{3})["\']', source)
    return [(code, int(year)) for year, code in found if code != "USA"]      # the U.S. keeps 2026 as the year a request without one means; 2027 and 2028 are further cycles


def countries():
    # Capabilities come from the existing calendar and election manifests.
    result = {code: dict(name=name, year=2026) for name, code in COUNTRY_ISO3.items() if name not in ("Scotland", "Wales")}
    for code, name in {
        "CAN": "Canada",
        "AUS": "Australia",
        "DEU": "Germany",
        "GBR": "United Kingdom",
        "PRT": "Portugal",
        "PER": "Peru",
        "COL": "Colombia",
        "CRI": "Costa Rica",
        "CHE": "Switzerland",
    }.items():
        result[code] = dict(name=name, year=2026)
    for file in ("legislative_manifest.json", "presidential_manifest.json", "combined_manifest.json"):
        try:
            data = json.loads((DATA / file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for event in data.get("events", []):
            code = event.get("iso3")
            name = event.get("country")
            if not code or not name:
                continue
            year = event.get("worldYear") or data.get("worldYear") or data.get("year") or 2027
            result.setdefault(code, dict(name=name, year=int(year)))
            if not event.get("parent"):
                result[code]["year"] = int(year)
    # The existing polling navigation already declares the year for several
    # bespoke 2027 country views. Reuse it rather than invent election dates.
    try:
        template = (DATA.parents[1] / "templates/base.html").read_text(encoding="utf-8")
        for code, y in re.findall(r'href="/\?country=([A-Z]{3})&year=(20\d{2})"', template):
            if code in result:
                result[code]["year"] = int(y)
    except OSError:
        pass
    for script in ("map_app.js", "angola.js", "nigeria.js"):          # the scripts that register a country in a later world year
        source = DATA.parent / "js" / script
        try:
            for code, year in _registered_country_years(str(source), source.stat().st_mtime_ns):
                if code in result:
                    result[code]["year"] = year
        except OSError:
            pass
    for code, entry in result.items():
        # These existing national overviews have both a 2026 map and a 2027
        # map/shell; other countries keep their own registered election year.
        entry["years"] = [2026, 2027, 2028] if code == "USA" else [2026, 2027] if code in ("CAN", "GBR", "DEU", "AUS") else [entry["year"]]
    return result


def match_country(text, entries=None):
    for code, entry in sorted((entries or countries()).items(), key=lambda kv: -len(kv[1]["name"])):
        if any(contains(text, name) for name in [entry["name"], *COUNTRY_ALIASES.get(code, [])]):
            return code, entry
    return None


def _race_path(race, year, polls):
    if polls:
        return f"/polls/{race.id}"
    if race.office.type in (OfficeType.STATE_LEG_LOWER, OfficeType.STATE_LEG_UPPER):
        chamber = "lower" if race.office.type == OfficeType.STATE_LEG_LOWER else "upper"
        if race.office.state_fips == "31":
            chamber = "legislature"
        return "/?" + urlencode(
            dict(office="STATE_LEGISLATIVE", state=race.office.state_fips, chamber=chamber, district=race.office.district, race=race.id, election=race.election_type.value, year=year)
        )
    return f"/state/{race.office.state_fips}?" + urlencode(dict(race=race.id, year=year))


def resolve(text: str, db: Session, *, year=2026, state_fips=None, office_type=None, race_id=None, country_iso3=None):
    context_year = year
    raw = re.sub(WAKE_PREFIX, "", text.strip(), flags=re.I)
    q = normalized(raw)
    q = re.sub(r"\btwo thousand and twenty\b", "two thousand twenty", q)
    for phrase, y in [("twenty twenty six", "2026"), ("twenty twenty seven", "2027"), ("twenty twenty eight", "2028"), ("two thousand twenty six", "2026"), ("two thousand twenty seven", "2027"), ("two thousand twenty eight", "2028")]:
        q = q.replace(phrase, y)
    found_year = re.search(r"\b(20\d{2})\b", q)
    year = int(found_year[1]) if found_year else year
    db.info["election_year"] = year
    if not q:
        return reply("Yes, Boss? What would you like to see?")
    if re.search(r"\b(delete|erase|import|execute|powershell|terminal command)\b", q):
        return reply("I can navigate and display data, but I do not edit election records or run system commands.")
    if re.search(r"\b(help|commands|what can you|what do you)\b", q):
        return reply(HELP)
    if q in ("hello", "hi", "are you there"):
        return reply("I'm here, Boss. What would you like to see?")
    if q in ("stop listening", "disable microphone", "microphone off", "go to sleep"):
        return reply("Microphone off.", dict(kind="control", control="listen_off"))
    controls = [
        (r"^(?:please )?(?:go |take me )?back(?: please)?$", "back", None),
        (r"\bzoom in\b", "zoom", "in"),
        (r"\bzoom out\b", "zoom", "out"),
        (r"\breset (?:the )?(?:zoom|view)\b", "zoom", "reset"),
        (r"\b(?:3 ?d|three[ -]?d(?:imensional)?)(?: population)? map\b|\bpopulation map\b", "map_type", "POPULATION3D"),
        (r"\bgeographic(?:al)? map\b", "map_type", "GEOGRAPHIC"),
        (r"\b(?:shade|colour|color)(?: (?:it|the map))? (?:by )?(?:flat|solid)\b", "shade", "RAW"),
        (r"\b(?:shade|colour|color).*votes (?:left|remaining)\b", "shade", "VOTES_LEFT"),
        (r"\b(?:shade|colour|color).*(?:party|candidate|margin|strength)\b", "shade", "MARGIN"),
        (r"\b(?:open|show) (?:the )?(?:election )?calendar\b", "calendar", None),
        (r"\b(?:open|show) settings\b", "settings", None),
        (r"\b(?:start|enable|turn on) broadcasting\b", "broadcast", "on"),
        (r"\b(?:stop|disable|turn off) broadcasting\b", "broadcast", "off"),
        (r"\b(?:enter|enable|turn on) full ?screen\b", "fullscreen", "on"),
        (r"\b(?:exit|disable|turn off|leave) full ?screen\b", "fullscreen", "off"),
    ]
    for pattern, control, value in controls:
        if re.search(pattern, q):
            return reply("Certainly.", dict(kind="control", control=control, value=value))
    if re.search(r"^(?:click|press) (?:the )?(.+?)(?: button)?$", q):
        label = re.sub(r"^(?:click|press) (?:the )?", "", raw, flags=re.I)
        label = re.sub(r" button$", "", label, flags=re.I)
        return reply("Certainly.", dict(kind="control", control="visible_button", value=label))
    if year not in (2026, 2027, 2028):
        return reply("The available election map years are 2026, 2027 and 2028. Which would you like?")
    if contains(q, "world map"):
        return nav("/?" + urlencode(dict(year=year)), "Showing the world map.")
    if contains(q, "faq"):
        return nav("/faq", "Opening the FAQ.")
    if re.search(r"poll(?:ing|ster)? (?:grades?|grading|scores?|ratings?)", q):
        return nav("/polls/grading", "Opening poll grading.")
    if contains(q, "generic ballot"):
        return nav("/polls/generic-ballot", "Opening generic congressional ballot polls.")
    topics = {"presidential approval": "PRESIDENTIAL_APPROVAL", "dsa": "DSA_FAVORABILITY_IND", "right direction": "RIGHT_DIRECTION", "important issues": "MOST_IMPORTANT_ISSUE"}
    for term, topic in topics.items():
        if contains(q, term):
            return nav("/polls/topic/" + topic, "Opening the requested polling series.")
    polls = bool(re.search(r"\bpolls?\b|\bpolling\b", q))
    detected = next(((k, n) for pattern, k, n in OFFICES if re.search(pattern, q)), None)
    if not detected and re.search(r"\b(?:\d+(?:st|nd|rd|th)?|" + "|".join(NUMBERS) + r") (?:congressional )?district\b", q):
        detected = ("HOUSE", "House")
    state = None
    states = sorted(db.query(State).all(), key=lambda s: -len(s.name))
    state = next((item for item in states if contains(q, item.name)), None)
    for item in states if state is None else []:
        if re.search(r"\b" + re.escape(item.abbr.lower()) + r"\b", q):
            # "in" and "or" are ordinary words, not always Indiana/Oregon.
            if not contains(q, item.name) and item.abbr in ("IN", "OR", "ME", "HI", "OK") and item.abbr not in raw.split():
                continue
            state = item
            break
    explicit_state = state is not None
    entries = countries()
    country_match = match_country(q, entries)
    explicit_country = country_match is not None
    if not found_year and country_iso3 not in (None, "USA") and (
        explicit_state or (country_match and country_match[0] == "USA") or (detected and not explicit_country)
    ):
        # A U.S. destination should not silently inherit a foreign country's
        # election cycle. An explicitly spoken year always wins.
        year = entries["USA"]["year"]
        db.info["election_year"] = year
    national_request = bool(re.search(r"\b(national|nationwide|all states|across (?:the )?(?:country|states)|governorships|governors)\b", q)) and (
        detected is not None or country_iso3 in (None, "USA") or (country_match and country_match[0] == "USA")
    )
    new_scope = explicit_state or explicit_country or year != context_year or national_request
    if new_scope:
        race_id = None
        if explicit_state or explicit_country or year != context_year:
            office_type = None
    if re.search(r"^(?:select|switch to) (?:the )?(.+?)(?: button)?$", q) and not (
        explicit_state or explicit_country or found_year or detected or re.search(r"\b(primary|primaries|general|polls?|elections?|district)\b", q)
    ):
        label = re.sub(r"^(?:select|switch to) (?:the )?", "", raw, flags=re.I)
        label = re.sub(r" button$", "", label, flags=re.I)
        return reply("Certainly.", dict(kind="control", control="visible_button", value=label))
    if country_match is None and state is None and country_iso3 not in (None, "USA"):
        entry = entries.get(country_iso3)
        if entry and not detected and not national_request and not re.search(r"\bswing maps?\b", q):
            country_match = (country_iso3, entry)
    if country_match and country_match[0] != "USA" and state is None:
        code, entry = country_match
        if polls:
            from ingestion.polling_sources import SOURCES

            if code not in {source.country for source in SOURCES}:
                return reply(f"No polling view is configured for {entry['name']} in this program. I can still open its election map.")
        country_year = year if found_year or year in entry["years"] else entry["year"]
        if not polls and country_year not in entry["years"]:
            supported = ", ".join(map(str, entry["years"]))
            return reply(f"The {entry['name']} map is available for {supported}, not {country_year}. Please choose an available year.")
        path = "/polls?" + urlencode(dict(country=code)) if polls else "/?" + urlencode(dict(country=code, year=country_year))
        if polls and code == "ESP":
            # Spain has one existing national polling table. Open its data,
            # rather than stopping at the country directory's intermediate card.
            path = "/polls/spain"
        return nav(path, f"Opening {entry['name']}{' polls' if polls else ' election map'}.")
    if re.search(r"\b(early vot|early ballot)", q):
        kind, label = "EARLY_VOTE", "early voting"
    elif re.search(r"\b(?:voter|party) registration", q):
        kind, label = "VOTER_REGISTRATION", "voter registration"
    elif contains(q, "margin map"):
        kind, label = "MARGIN_MAP", "margin maps"
    elif re.search(r"\bswing maps?\b", q):
        kind, label = "SWING_MAP", "2026 swing map"
    elif re.search(r"\b(demographic|ethnicity|education|age map)", q):
        kind, label = "DEMOGRAPHIC_MAP", "demographic maps"
    else:
        if not detected and not re.search(r"\b(polls?|polling|results?|elections?|primary|primaries|district|votes?)\b", q):
            kind, label = None, "election"
        else:
            kind, label = detected or (office_type, "election")
    if state is None and state_fips and not country_match and not national_request:
        state = db.get(State, state_fips)
    if kind == "SWING_MAP":
        if found_year and year != 2026:
            return reply("The 2026 Swing Map compares 2024 President with 2026 general-election results. Please choose 2026.")
        year = 2026
    if kind == "EARLY_VOTE":
        if found_year and year != 2026:
            return reply("The Early Voting Map is for the 2026 general election. Please choose 2026.")
        year = 2026
    if kind in ("EARLY_VOTE", "VOTER_REGISTRATION", "MARGIN_MAP", "DEMOGRAPHIC_MAP", "SWING_MAP"):
        params = dict(office=kind, year=year)
        if state:
            params["state"] = state.fips
        return nav("/?" + urlencode(params), f"Showing {state.name + ' ' if state else ''}{label}.")
    if state is None:
        if polls and not kind:
            return nav("/polls", "Opening election polls.")
        if kind:
            national = "STATE_LEGISLATIVE" if kind.startswith("STATE_LEG_") else kind
            if national not in ("SENATE", "HOUSE", "HOUSE_SPECIAL", "GOVERNOR", "STATE_LEGISLATIVE"):
                return reply("Which state would you like?")
            return nav("/?" + urlencode(dict(office=national, year=year)), f"Opening the {year} U.S. {label} map.")
        if country_match:
            return nav("/?" + urlencode(dict(country="USA", year=year)), "Opening the U.S. map.")
        if found_year and not kind:
            return nav("/?" + urlencode(dict(year=year)), f"Showing the {year} world map.")
        return reply("I did not find a matching view. Please name a state, country, race or map control. Say help for examples.")
    if race_id and not detected and kind in (None, office_type) and not re.search(r"\b(primary|primaries|general|republican|democrat(?:ic)?|district|runoff)\b", q):
        selected = db.get(Race, race_id)
        if selected and selected.office.state_fips == state.fips and selected.election_date.year == year:
            return nav(_race_path(selected, year, polls), f"Opening {'polls' if polls else 'results'} for the selected race.")
    if kind == "STATE_LEGISLATIVE" or kind in ("STATE_LEG_UPPER", "STATE_LEG_LOWER") and not re.search(r"\bdistrict\b", q):
        params = dict(office="STATE_LEGISLATIVE", state=state.fips, year=year)
        if state.fips == "31":
            params["chamber"] = "legislature"
        elif kind != "STATE_LEGISLATIVE":
            params["chamber"] = "upper" if kind == "STATE_LEG_UPPER" else "lower"
        return nav("/?" + urlencode(params), f"Opening {state.name} {label} elections.")
    if not kind:
        return nav("/state/" + state.fips + "?" + urlencode(dict(year=year)), f"Opening {state.name}.")
    try:
        office = OfficeType(kind)
    except ValueError:
        return reply("That map is not available here yet.")
    query = (
        db.query(Race)
        .join(Office)
        .options(joinedload(Race.office))
        .filter(Office.state_fips == state.fips, Office.type == office, Race.election_date >= date(year, 1, 1), Race.election_date < date(year + 1, 1, 1))
    )
    primary = bool(re.search(r"\b(primary|primaries|republican|democratic|democrat)\b", q))
    query = query.filter(Race.election_type == (ElectionType.PRIMARY if primary else ElectionType.GENERAL))
    party = "REP" if contains(q, "republican") else "DEM" if re.search(r"\bdemocrat(?:ic)?\b", q) else None
    if party:
        query = query.filter(Race.party == party)
    district = re.search(r"\bdistrict (\d+[a-z]?|" + "|".join(NUMBERS) + r")\b", q)
    if not district:
        district = re.search(r"\b(\d+|" + "|".join(NUMBERS) + r")(?:st|nd|rd|th)? (?:congressional )?district\b", q)
    rows = query.order_by(Race.election_date.desc(), Race.id).all()
    if district:
        num = NUMBERS.get(district[1], district[1]).lstrip("0") or "0"
        rows = [r for r in rows if (r.office.district or "").lower().lstrip("0") == num]
    if kind == "BALLOT_MEASURE":
        number = re.search(r"\b(?:measure|proposition|question|amendment)(?: number)? (\d+|[a-z])\b", q)
        if number:
            rows = [r for r in rows if normalized(r.office.district or "") == number[1]]
    if contains(q, "runoff"):
        rows = [r for r in rows if r.is_runoff]
    elif primary and any(not r.is_runoff for r in rows):
        rows = [r for r in rows if not r.is_runoff]
    if len(rows) == 1:
        race = rows[0]
        return nav(_race_path(race, year, polls), f"Opening {year} {state.name} {label} {'polls' if polls else 'results'}.")
    if not rows:
        return reply(f"I couldn't find a matching {year} {state.name} {label} race in the program. Try a different year, district or election type.")
    choices = []
    for race in rows[:12]:
        name = race.office.title or f"{label}" + (f" District {race.office.district}" if race.office.district else "")
        suffix = " " + race.party if race.party else ""
        if race.is_runoff:
            suffix += " runoff"
        choices.append(dict(label=f"{name}{suffix} — {race.election_date}", action=dict(kind="navigate", path=_race_path(race, year, polls))))
    return reply(f"I found {len(rows)} matching races. Please choose one" + (" or specify a district or measure number." if len(rows) > 12 else "."), choices=choices)
