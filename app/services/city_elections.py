"""Results, calls and runoffs for the city mayoral elections still to come (the ingestion/local_elections files with an "upcoming" section).

The count is civicAPI's (free, no key): one citywide tally per contest, with its own "winner" / "advanced" marks. It is an election-night feed, never certified, and it gives no figures by council
district: those arrive when a city's official results are loaded into its file (ingestion/load_local_election.py). A city race is polled here and nowhere else.

A city race is called only on the feed's marks, and only where the city's own rule supports them ("upcoming.rule"): under a majority rule one marked leader needs more than half the vote (forty_five:
more than 45%), two marked candidates are a runoff; under top_two the two marked leaders advance; a plurality contest (partisan primaries and generals) has one marked leader. Where first choices
do not settle it (ranked: ranked-choice voting; districts: Richmond's five-of-nine-districts rule) the feed's one winner mark stands as it is. Arithmetic, the statewide decision desk and the NBC
feed never call one.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

import httpx

from app.models.election import Candidate, ElectionType, PollClose, Race, RaceStatus
from app.services.local_places import DATA_DIR, LOCAL_PLACE_FIPS
from app.services.results_provider import REPORTING_BASIS_SOURCE_PROGRESS, RaceResultRecord, ResultsProvider

LOG = logging.getLogger(__name__)
BASE = "https://civicapi.org/api/v2/race"
HEADERS = {"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}
PROVIDER = "civicapi:city_mayor"                    # the prefix lets a roster name the feed does not list stay uncounted instead of rejecting the batch
NO_PROGRESS_BASIS = "progress_unknown"              # the feed reads 0% on some counted contests: no "% in" figure is shown then
ROUND_TALLY = re.compile(r"first choice|ranked[- ]choice")      # a ranked-choice city's side tally, listed beside the contest itself
PARTY_WORDS = {"DEM": "democrat", "REP": "republican"}
# civicAPI sometimes opens a title with the state ("Nevada City of Reno Mayor").
STATE_NAMES = {"AK": "alaska", "AL": "alabama", "AZ": "arizona", "CA": "california", "CO": "colorado", "FL": "florida", "HI": "hawaii", "ID": "idaho", "IL": "illinois", "IN": "indiana",
               "KS": "kansas", "KY": "kentucky", "MD": "maryland", "MN": "minnesota", "MO": "missouri", "NC": "north carolina", "NE": "nebraska", "NJ": "new jersey", "NV": "nevada",
               "OH": "ohio", "OK": "oklahoma", "OR": "oregon", "PA": "pennsylvania", "TN": "tennessee", "TX": "texas", "VA": "virginia", "WI": "wisconsin"}
PAGES = 5                                           # a state's mayoral contests of one day, a hundred at a time
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}

_files: dict[tuple[str, int], tuple[int, dict]] = {}


def is_city_race(race) -> bool:
    return getattr(race.office, "state_fips", None) in LOCAL_PLACE_FIPS


def city_file(race, folder=DATA_DIR) -> dict | None:
    """The upcoming file of this race's city and year; None for a city election loaded already finished."""
    fips, day = race.office.state_fips, race.election_date
    if fips not in LOCAL_PLACE_FIPS or day is None:
        return None
    for path in folder.glob("*.json"):
        stamp = path.stat().st_mtime_ns
        key = (str(path), 0)
        held = _files.get(key)
        if held is None or held[0] != stamp:
            _files[key] = held = (stamp, json.loads(path.read_text(encoding="utf-8")))
        data = held[1]
        if data.get("fips") == fips and data.get("upcoming") and min(r["date"] for r in data["races"])[:4] == str(day.year):
            return data
    return None


# ---------- names ----------

def _words(name: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", name)
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    plain = re.sub(r'"[^"]*"|\u201c[^\u201d]*\u201d|\([^)]*\)|\'[^\']{2,}\'(?=\s)', " ", plain)      # nicknames
    words = re.sub(r"[.,]", " ", plain.casefold()).split()
    return [w for w in words if w not in SUFFIXES]


def match_names(names: list[str], candidates: list) -> dict[str, object]:
    """{feed name: the candidate it is}: the same full name, else the same first and last name, else the same last name and first initial where only one person on each side fits."""
    out: dict[str, object] = {}
    free = list(candidates)
    rules = (lambda w: tuple(w), lambda w: (w[0], w[-1]), lambda w: (w[0][0], w[-1]))
    for rule in rules:
        waiting = [n for n in names if n not in out and _words(n)]
        for name in waiting:
            key = rule(_words(name))
            fits = [c for c in free if _words(c.name) and rule(_words(c.name)) == key]
            if len(fits) == 1 and sum(rule(_words(n)) == key for n in waiting) == 1:
                out[name] = fits[0]
                free.remove(fits[0])
    return out


# ---------- the feed ----------

def names_city(title: str, city: str, state: str) -> bool:
    """Whether a contest's title is this city's mayor. Only the title says so: civicAPI's "district" is often the county, which holds other towns (Slaton's mayor is filed under Lubbock)."""
    title = " ".join(title.casefold().split())
    name = re.escape(city.casefold())
    opening = rf"^(?:{STATE_NAMES.get(state, state.casefold())} )?"
    of = r"(?:city and county|city|municipality) of (?:of )?"
    name = name.replace(r"st\.\ ", r"(?:st\.?|saint)\ ")                  # "St. Paul" is often written out
    return bool(re.match(rf"{opening}(?:{of}|metro |metropolitan )?{name}(?:-davidson| city| metro)?,? mayor(?:al)?\b", title)
                or re.match(rf"{opening}mayor (?:{of}|of )?{name}(?![\w-])(?! (?:beach|heights|park))", title))


def find_contest(rows: list[dict], city: str, state: str, day: date, party: str | None) -> int | None:
    """The one mayoral contest of this city, date and (for a party primary) party among a civicAPI search's rows; None when none or several fit."""
    fits = []
    for row in rows:
        title = str(row.get("election_name") or "").casefold()
        if row.get("type") != "Mayor" or row.get("province") != state or str(row.get("election_date") or "")[:10] != day.isoformat():
            continue
        if not names_city(title, city, state):
            continue
        parties = [code for code, word in PARTY_WORDS.items() if word in title]
        if parties != ([party] if party in PARTY_WORDS else []):
            continue
        fits.append((row.get("id"), title))
    if len(fits) > 1:                               # the contest itself, not the side tally of a round
        fits = [fit for fit in fits if not ROUND_TALLY.search(fit[1])] or fits
    return fits[0][0] if len(fits) == 1 and isinstance(fits[0][0], int) else None


class CityResultsProvider(ResultsProvider):
    STATE_FIPS_COVERAGE = LOCAL_PLACE_FIPS
    GENERAL_ELECTION_READY = True

    def __init__(self, session_factory=None, http_client: httpx.AsyncClient | None = None, today: date | None = None, folder=DATA_DIR):
        self.session_factory, self._http_client, self._today, self._folder = session_factory, http_client, today, folder
        self._ids: dict[int, int] = {}

    async def _json(self, url: str, params: dict | None = None) -> dict:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(10, connect=4), headers=HEADERS, follow_redirects=False)
        response = await self._http_client.get(url, params=params)
        response.raise_for_status()
        return response.json()

    async def fetch_results(self, race) -> list[RaceResultRecord] | None:
        data = city_file(race, self._folder)
        if data is None:
            return None
        today = self._today or datetime.now(ZoneInfo(data["timezone"])).date()
        day = race.election_date
        if day > today:
            return None
        city, state = data["name"].split(" (")[0], data["upcoming"]["state"]
        contest = self._ids.get(race.id)
        if contest is None:
            # Asked by state, not by name: a name search misses contests titled "City of ..." (Lubbock, May 2026).
            rows: list[dict] = []
            for _ in range(PAGES):
                found = await self._json(f"{BASE}/search", {"query": "", "province": state, "type": "Mayor", "startDate": day.isoformat(), "endDate": day.isoformat(),
                                                            "limit": 100, "offset": len(rows)})
                got = found.get("races") or []
                rows += got
                if not got or len(rows) >= (found.get("count") or 0):
                    break
            contest = find_contest(rows, city, state, day, race.party)
            if contest is None:
                return None
            self._ids[race.id] = contest
        detail = await self._json(f"{BASE}/{contest}")
        if detail.get("test_data") or str(detail.get("election_date") or "")[:10] != day.isoformat() or detail.get("province") != state:
            return None
        rows = [r for r in detail.get("candidates") or [] if str(r.get("name") or "").strip() and isinstance(r.get("votes"), int) and r["votes"] >= 0]
        total = sum(r["votes"] for r in rows)
        if total <= 0:
            return None
        matched = match_names([r["name"] for r in rows], race.candidates)
        missing = [r for r in rows if r["name"] not in matched]
        if missing or any(c.withdrawn for c in matched.values()):
            self._complete_ballot(race.id, missing, [c.id for c in matched.values() if c.withdrawn])
            return None                             # the next poll reads the whole ballot: never a partial batch
        try:
            share_in = float(detail.get("percent_reporting") or 0) / 100
        except (TypeError, ValueError):
            share_in = 0.0
        try:
            published = datetime.fromisoformat(str(detail.get("last_updated")).replace("Z", "+00:00"))
        except ValueError:
            published = None
        now = datetime.now(timezone.utc)
        first_choices = "first choice" in str(detail.get("election_name") or "").casefold()      # not the result of a ranked-choice contest: never a call
        return [RaceResultRecord(
            candidate_external_id=matched[r["name"]].name, candidate_id=matched[r["name"]].id, county_fips=None, votes=r["votes"], vote_pct=r["votes"] / total,
            pct_reporting=min(share_in, 1.0), is_final=False, timestamp=now, reporting_basis=REPORTING_BASIS_SOURCE_PROGRESS if share_in > 0 else NO_PROGRESS_BASIS,
            source_published_at=published, source_provider=PROVIDER, network_call=not first_choices and bool(r.get("winner") or r.get("advanced")),
        ) for r in rows]

    def _complete_ballot(self, race_id: int, missing: list[dict], returned: list[int]) -> None:
        """People on the feed's ballot whom the declared list lacks (or had struck) join the race."""
        if self.session_factory is None:
            return
        with self.session_factory() as db:
            for row in missing:
                party = next((code for code, word in PARTY_WORDS.items() if word in str(row.get("party") or "").casefold()), "NP")
                db.add(Candidate(race_id=race_id, name=str(row["name"]).strip()[:200], party=party, incumbent=bool(row.get("incumbent")), withdrawn=False))
                LOG.info("city race %s: %r added from the results feed", race_id, row["name"])
            for candidate_id in returned:
                db.get(Candidate, candidate_id).withdrawn = False
            db.commit()

    async def aclose(self) -> None:
        if self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None


# ---------- calls ----------

def decide(race, data: dict, records: list) -> dict[int, str]:
    """{candidate id: "winner" | "advanced"} as far as the feed's marks and the city's rule support it; {} while the race is not to be called."""
    rows = sorted((r for r in records if r.county_fips is None and r.votes is not None), key=lambda r: -r.votes)
    total = sum(r.votes for r in rows)
    marked = [r for r in rows if r.network_call]
    if total <= 0 or not marked:
        return {}
    first_round = race.election_type == ElectionType.PRIMARY and not race.party
    rule = data["upcoming"]["rule"]
    leads = len(marked) == 1 and marked[0] is rows[0] and (len(rows) == 1 or rows[0].votes > rows[1].votes)
    top_two = len(marked) == 2 and len(rows) >= 2 and {r.candidate_id for r in marked} == {r.candidate_id for r in rows[:2]} and (len(rows) == 2 or rows[1].votes > rows[2].votes)
    if rule in ("ranked", "districts"):             # the leader in first choices (or citywide) need not be the winner
        if len(marked) == 1:
            return {marked[0].candidate_id: "winner"}
        return {r.candidate_id: "advanced" for r in marked} if rule == "districts" and first_round and len(marked) == 2 else {}
    if not first_round:
        return {marked[0].candidate_id: "winner"} if leads else {}
    if top_two:
        return {r.candidate_id: "advanced" for r in marked} if rows[0].votes <= total / 2 or rule == "top_two" else {}
    needed = {"majority": 0.5, "forty_five": 0.45, "plurality": 0.0}.get(rule)
    if leads and needed is not None and marked[0].votes > needed * total:
        return {marked[0].candidate_id: "winner"}
    return {}


def apply_outcome(db, race, verdict: dict[int, str]) -> list[int]:
    """Writes a called race's marks on its figures and carries whoever goes on to the next round, creating a runoff only now that one is needed. Returns the ids of the races that changed."""
    from app.services import race_calling_service

    data = city_file(race)
    if data is None or race.status != RaceStatus.CALLED:
        return []
    changed: set[int] = set()
    db.flush()
    rows = race_calling_service.statewide_latest_snapshots(db, race.id)
    if verdict:
        advancing = "advanced" in verdict.values()
        for row in rows:
            winner = verdict.get(row.candidate_id) == "winner"
            advanced = (verdict.get(row.candidate_id) == "advanced") if advancing else None
            if row.winner != winner or row.advanced != advanced:
                row.winner, row.advanced = winner, advanced
                changed.add(race.id)
    goes_on = [i for i, mark in verdict.items() if mark == "advanced" or (race.party and mark == "winner")]
    if goes_on:
        following = _next_round(db, race, data)
        if following is None:
            LOG.warning("city race %s goes to another round whose date %s does not state yet", race.id, data["name"])
        else:
            held = list(db.query(Candidate).filter(Candidate.race_id == following.id).all())
            for person in db.query(Candidate).filter(Candidate.id.in_(goes_on)).all():
                if not match_names([person.name], held):
                    db.add(Candidate(race_id=following.id, name=person.name, party=person.party, incumbent=person.incumbent, withdrawn=False, photo_url=person.photo_url))
                    changed.add(following.id)
    if changed:
        db.commit()
    return sorted(changed)


def _next_round(db, race, data: dict) -> Race | None:
    later = (db.query(Race).filter(Race.office_id == race.office_id, Race.election_type == ElectionType.GENERAL, Race.election_date > race.election_date,
                                   Race.election_date < date(race.election_date.year + 1, 1, 1)).order_by(Race.election_date).execution_options(all_election_years=True).first())
    if later is not None:
        return later
    when = data["upcoming"].get("runoff")
    if not when or when <= race.election_date.isoformat():
        return None
    day = date.fromisoformat(when)
    fips = race.office.state_fips
    if db.query(PollClose).filter(PollClose.state_fips == fips, PollClose.election_date == day).first() is None:
        db.add(PollClose(state_fips=fips, election_date=day, local_close_time=time.fromisoformat(data["close"]), timezone=data["timezone"], notes=data["close_note"]))
    following = Race(office_id=race.office_id, election_type=ElectionType.GENERAL, election_date=day, party=None, is_runoff=False, status=RaceStatus.UPCOMING)
    db.add(following)
    db.flush()
    return following
