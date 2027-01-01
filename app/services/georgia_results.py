"""Georgia contest identity and candidate matching, shared by live/backfill paths.

No fuzzy race/name matching and no inferred vote totals or certification.
Reviewed title/name aliases live in ingestion, alongside their source URLs.
"""

from functools import lru_cache
import json
from pathlib import Path
import re
import time
import unicodedata

from app.models.election import ElectionType, OfficeType, Race
from app.services import enhanced_voting_client as ev

CONFIG = Path(__file__).resolve().parents[2] / "ingestion/georgia_results_review.json"
_seen = {"path": None, "at": 0, "data": None}


@lru_cache(maxsize=2)
def _read(path, stamp):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def review():
    now = time.monotonic()
    if _seen["path"] == str(CONFIG) and _seen["data"] is not None and now - _seen["at"] < 2:
        return _seen["data"]
    data = _read(str(CONFIG), CONFIG.stat().st_mtime_ns) if CONFIG.exists() else {}
    _seen.update(path=str(CONFIG), at=now, data=data)
    return data


def reviewed_race_ids(race_ids):
    """Those of `race_ids` that have a reviewed official roster."""
    rosters = review().get("official_rosters", {})
    return [race_id for race_id in race_ids if str(race_id) in rosters]


def official_candidate_ids(race_id, db=None):
    if db is None or str(race_id) not in review().get("official_rosters", {}):
        return None
    race = db.get(Race, race_id)
    return roster_ids(race)


def roster_ids(race):
    item = review().get("official_rosters", {}).get(str(race.id)) if race else None
    if not item:
        return None
    if race is None or race.office.state_fips != "13" or str(race.election_date) != item.get("election_date") or race.office.type.value != item.get("office_type"):
        return None
    return frozenset(item["candidate_ids"])


def active_candidates(race):
    ids = roster_ids(race) if race.office.state_fips == "13" else None
    return [c for c in race.candidates if not c.withdrawn and (ids is None or c.id in ids)]


def key(text):
    text = ev.clean_georgia_candidate_name(text)
    text = unicodedata.normalize("NFKD", text)
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)).lower()))


def party(text):
    return {"republican": "REP", "rep": "REP", "democrat": "DEM", "democratic": "DEM", "dem": "DEM", "libertarian": "LIB", "lib": "LIB", "independent": "IND", "ind": "IND"}.get(
        str(text or "").strip().lower(), str(text or "").upper()
    )


def option_party(option):
    explicit = party((option.get("party") or {}).get("abbreviation"))
    if explicit:
        return explicit
    suffix = re.search(r"\s+-\s+(Rep|Dem|Lib|Ind)\s*$", ev._english_text(option.get("name")), re.I)
    return party(suffix[1]) if suffix else None


def classify(contest):
    """Only the program's federal/statewide/legislative/measure scope."""
    name = key(ev._english_text(contest.get("name")))
    number = re.search(r"\bdistrict\s+(\d+)\b", name)
    district = number[1].zfill(3) if number else None
    if name.startswith("state house of representatives") or name.startswith("state representative"):
        return OfficeType.STATE_LEG_LOWER, district, None
    if name.startswith("state senate") or name.startswith("state senator"):
        return OfficeType.STATE_LEG_UPPER, district, None
    if name.startswith("us house of representatives"):
        return OfficeType.HOUSE, number[1].zfill(2) if number else None, None
    for label, kind in [
        ("us senate", OfficeType.SENATE),
        ("lieutenant governor", OfficeType.LIEUTENANT_GOVERNOR),
        ("governor", OfficeType.GOVERNOR),
        ("attorney general", OfficeType.ATTORNEY_GENERAL),
        ("secretary of state", OfficeType.SECRETARY_OF_STATE),
    ]:
        if name == label or name.startswith(label + " rep") or name.startswith(label + " dem"):
            return kind, None, None
    for title, source in review().get("office_titles", {}).items():
        if name == key(source) or name in (key(source) + " rep", key(source) + " dem"):
            return OfficeType.OTHER_STATEWIDE, None, title
    amendment = re.fullmatch(r"proposed constitutional amendment (\d+)", name)
    if amendment:
        return OfficeType.BALLOT_MEASURE, "Amendment " + amendment[1], ev._english_text(contest["name"])
    return None


def match_contest(contests, race):
    candidates = list(contests)
    if race.election_type == ElectionType.PRIMARY and race.party:
        wanted = party(race.party)
        candidates = [
            c
            for c in candidates
            if party(c.get("partyName")) == wanted or not c.get("partyName") and re.search(r"\b" + ("rep" if wanted == "REP" else "dem") + r"\s*$", ev._english_text(c.get("name")), re.I)
        ]
    kind = OfficeType.HOUSE if race.office.type == OfficeType.HOUSE_SPECIAL else race.office.type
    if kind == OfficeType.OTHER_STATEWIDE:
        source = review().get("office_titles", {}).get(race.office.title)
        matches = [c for c in candidates if classify(c) == (kind, None, race.office.title)] if source else []
        return matches[0] if len(matches) == 1 else None
    return ev.match_contest(candidates, kind, race.office.district)


def bind_candidates(contest, candidates):
    """Full unique source roster, or none. Middle initials alone may differ."""
    aliases = review().get("candidate_aliases", {})

    def normalized(name):
        value = key(name)
        value = aliases.get(value, value)
        return " ".join(word for word in value.split() if len(word) > 1)

    out = {}
    for option in (contest.get("summaryResults") or {}).get("ballotOptions") or []:
        source = ev._english_text(option.get("name"))
        full = aliases.get(key(source), key(source))
        matches = [c for c in candidates if aliases.get(key(c.name), key(c.name)) == full]
        if len(matches) > 1:
            # Historical imports sometimes created a second candidate with
            # the literal '(Rep)' / '(I) (Dem)' suffix in its name. Keep the
            # established, unannotated identity; never sum the duplicates.
            plain = [c for c in matches if c.name.strip() == ev.clean_georgia_candidate_name(c.name).strip()]
            if len(plain) == 1:
                matches = plain
            elif plain and len({(aliases.get(key(c.name), key(c.name)), party(c.party)) for c in plain}) == 1 and all(c.id is not None for c in plain):
                # Exact same full name and party imported twice. Retain the
                # oldest canonical ID, leaving both historical rows intact.
                matches = [min(plain, key=lambda c: c.id)]
        if not matches:
            matches = [c for c in candidates if normalized(c.name) == normalized(source)]
        if len(matches) != 1 or any(c is matches[0] for c in out.values()):
            return None
        out[source] = matches[0]
    return out or None


def projection_candidate(race, records):
    """Reviewed published calls remain projections, never certification."""
    if race.office.state_fips != "13":
        return None
    item = review().get("published_calls", {}).get(str(race.id))
    if not item or race.election_type != ElectionType.GENERAL or str(race.election_date) != item.get("election_date"):
        return None
    if race.office.type.value != item.get("office_type") or race.office.title != item.get("office_title"):
        return None
    # One reviewed, explicit publisher call plus a matching official vote lead
    # is sufficient, as with the existing NBC adapter. Copies are not counted
    # as additional independent calls and a lead-only report is not a call.
    if not any(s.get("kind") == "CALL" and s.get("publisher") and s.get("url", "").startswith("https://") for s in item.get("sources", [])):
        return None
    rows = [r for r in records if r.county_fips is None]
    if not rows or sum(r.votes or 0 for r in rows) <= 0:
        return None
    top = max(r.votes for r in rows)
    leaders = [r for r in rows if r.votes == top]
    from app.services.runoff_states import general_runoff_date

    if general_runoff_date("GA", race.office.type, race.election_date) and top <= sum(r.votes for r in rows) / 2:
        return None
    return leaders[0].candidate_id if len(leaders) == 1 and leaders[0].candidate_id == item.get("candidate_id") else None
