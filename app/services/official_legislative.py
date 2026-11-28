"""Official legislative returns, with reviewed database identities.

Indiana's published JSON and Maryland's HTML include actual county rows. Texas's
accessible SOS HTML export carries district totals; it has no local links or
rows, and the separate interactive portal currently blocks automated access.
No Texas county votes are allocated from district totals. Existing local
observations remain stored. No election-night percentage implies certification.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from app.models.election import ElectionType, STATE_LEGISLATIVE_OFFICE_TYPES
from app.services.results_provider import ResultsProvider, RaceResultRecord, REPORTING_BASIS_SOURCE_PROGRESS
from app.services.us_general_results import name_key

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "ingestion/official_legislative_bindings.json"
DAY = "2026-11-03"
IN_BASE = "https://enr.indianavoters.in.gov/site/data/"
TX_URL = "https://electionresults.sos.state.tx.us/results.html"
MD_BASE = "https://elections.maryland.gov/elections/2026/General_results/"


@lru_cache(maxsize=2)
def _read(path, stamp):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("election_date") != DAY:
        raise ValueError("wrong legislative registry date")
    return data


REGISTRY_RECHECK_SECONDS = 2.0
_registry_seen = {"path": None, "at": 0.0, "value": None}


def registry():
    """The bindings file, re-checked on disk at most every REGISTRY_RECHECK_SECONDS: every race asks for it on every poll cycle, on the event loop, and the stat calls were a measured hotspot."""
    now = time.monotonic()
    path = str(CONFIG)
    seen = _registry_seen
    if seen["value"] is not None and seen["path"] == path and now - seen["at"] < REGISTRY_RECHECK_SECONDS:
        return seen["value"]
    value = _read(path, CONFIG.stat().st_mtime_ns) if CONFIG.exists() else {"races": {}}
    seen.update(path=path, at=now, value=value)
    return value


def items(value):
    return value if isinstance(value, list) else [value] if isinstance(value, dict) else []


def root(value):
    return value.get("Root", value)


def party(value):
    return {"D": "DEM", "R": "REP", "L": "LIB", "I": "IND", "N": "NP", "O": "OTHER", "G": "GRN", "DEMOCRATIC": "DEM", "REPUBLICAN": "REP", "LIBERTARIAN": "LIB", "GREEN": "GRN", "WRITE-IN": "NP"}.get(
        str(value).upper(), value
    )


def district_key(value):
    match = re.fullmatch(r"0*(\d+)([A-Za-z]?)", str(value))
    return str(int(match[1])) + match[2].upper() if match else str(value)


def parse_maryland_page(html, *, county_name=None):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.find("h1")
    text = soup.get_text(" ", strip=True)
    if title is None or not title.get_text(" ", strip=True).startswith("Unofficial 2026 Gubernatorial General Election Results"):
        raise ValueError("wrong Maryland election/stage")
    if county_name:
        normalize = lambda n: name_key(n.replace("Saint ", "St. "))
        actual = title.get_text(" ", strip=True).split("Results for ", 1)[-1]
        if normalize(actual.removesuffix(" County")) != normalize(county_name.removesuffix(" County")):
            raise ValueError("wrong Maryland county")
    update = re.search(r"Last refreshed:\s*(\d{2}/\d{2}/2026\s+\d{2}:\d{2}:\d{2}\s+[AP]M)", text)
    if not update:
        raise ValueError("Maryland source timestamp missing")
    published = datetime.strptime(update[1], "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=ZoneInfo("America/New_York")).isoformat()
    result = {}
    for table in soup.select("table.table-banded"):
        chamber = table.find_previous("h2")
        kind = {"State Senator": "STATE_LEG_UPPER", "House of Delegates": "STATE_LEG_LOWER"}.get(chamber.get_text(" ", strip=True) if chamber else "")
        if kind is None:
            continue
        heading = table.find_previous("h3")
        match = re.fullmatch(r"District (\d+[A-Z]?)", heading.get_text(" ", strip=True) if heading else "")
        if not match:
            raise ValueError("Maryland district missing")
        district = district_key(match[1])
        key = f"{kind}:{district}"
        choices = []
        headers = [h.get_text(" ", strip=True) for h in table.select("thead th")]
        if headers[:2] != ["Name", "Party"] or "Total" not in headers:
            raise ValueError("Maryland table schema changed")
        total_index = headers.index("Total")
        for tr in table.select("tbody tr"):
            cells = tr.find_all("td")
            values = [c.get_text(" ", strip=True) for c in cells]
            if not values or values[0] == "Totals":
                continue
            if len(values) != len(headers):
                raise ValueError("Maryland partial row")
            name = values[0]
            p = party(values[1]) if values[1] else "NP"
            raw = values[total_index].replace(",", "")
            if not raw.isdigit():
                raise ValueError("Maryland missing/invalid total")
            choices.append(dict(key=name_key(name) + "|" + p, name=name, party=p, votes=int(raw)))
        context = ""
        for sibling in heading.next_siblings:
            if sibling is table.parent:
                break
            context += (sibling.get_text(" ", strip=True) if hasattr(sibling, "get_text") else str(sibling)) + " "
        progress = re.search(r"(\d+) of (\d+) election day precincts reported", context)
        fraction = int(progress[1]) / int(progress[2]) if progress and int(progress[2]) else 0.0
        if key in result:
            raise ValueError("duplicate Maryland district")
        result[key] = dict(key=key, office_type=kind, district=district, source_id=key, choices=choices, locals={}, published=published, progress=fraction, certified=False)
    return result


def parse_maryland(national_pages, county_pages):
    result = {}
    for html in national_pages:
        parsed = parse_maryland_page(html)
        if set(parsed) & set(result):
            raise ValueError("duplicate Maryland chamber")
        result.update(parsed)
    for unit, (name, html) in county_pages.items():
        for key, local in parse_maryland_page(html, county_name=name).items():
            if key not in result:
                raise ValueError("Maryland local contest missing from national feed")
            result[key]["locals"][unit] = local["choices"]
            result[key].setdefault("local_progress", {})[unit] = local["progress"]
    if not result:
        raise ValueError("Maryland legislative results missing")
    return result


def parse_indiana(settings, categories):
    settings = root(settings)
    if settings.get("CurrentElection") != "11/03/2026" or settings.get("ElectionType") != "G" or settings.get("StateFP") != "18":
        raise ValueError("wrong Indiana election date/stage/state")
    results = {}
    for kind, payload in categories.items():
        data = root(payload)
        category = data["OfficeCategory"]
        expected = "State Senator" if kind == "STATE_LEG_UPPER" else "State Representative"
        if category.get("OFFICE_CATEGORY_NAME") != expected:
            raise ValueError("wrong Indiana chamber")
        published = datetime.fromisoformat(data["WriteTime"]).replace(tzinfo=ZoneInfo("America/Indiana/Indianapolis"))
        for region in items(category.get("Regions", {}).get("Region")):
            district = region["MAP_JURISDICTION_NAME"]
            if not re.fullmatch(r"\d+", district):
                raise ValueError("unrecognized Indiana district")
            key = f"{kind}:{int(district)}"
            choices = {}
            locals = {}
            office_id = None
            for race in items(region.get("Races", {}).get("Race")):
                if office_id is not None and office_id != race["OFFICEID"]:
                    raise ValueError("mixed Indiana offices")
                office_id = race["OFFICEID"]
                unit = race["Jurisdiction"]["FIPS"]
                if not re.fullmatch("18[0-9]{3}", unit) or unit in locals:
                    raise ValueError("duplicate/invalid Indiana county")
                local = []
                for c in items(race.get("Candidates", {}).get("Candidate")):
                    cid = str(c["CANDIDATEID"])
                    name = c["NAME_ON_BALLOT"]
                    v = c["TOTAL_VOTES"]
                    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                        raise ValueError("invalid Indiana votes")
                    p = party(c["PARTY_ABBREV"])
                    aliases = []
                    if "," in c.get("CandidateName", ""):
                        surname, given = c["CandidateName"].split(",", 1)
                        aliases = [given.strip().split()[0] + " " + surname.strip()]
                    if cid not in choices:
                        choices[cid] = dict(key=cid, name=name, party=p, aliases=aliases, votes=0)
                    if name_key(choices[cid]["name"]) != name_key(name) or choices[cid]["party"] != p:
                        raise ValueError("Indiana identity changed within county rows")
                    choices[cid]["votes"] += v
                    local.append(dict(key=cid, name=name, party=p, votes=v))
                if len({c["key"] for c in local}) != len(local):
                    raise ValueError("duplicate Indiana choice")
                locals[unit] = local
            if key in results:
                raise ValueError("duplicate Indiana district")
            summaries = items(region.get("RegionSummary", {}).get("Race"))
            summary_choices = [c for r in summaries for c in items(r.get("Candidates", {}).get("Candidate"))]
            summary = {(name_key(c["NAME_ON_BALLOT"]), party(c["PARTY"])): c["TOTAL"] for c in summary_choices}
            actual = {(name_key(c["name"]), c["party"]): c["votes"] for c in choices.values()}
            if len(summary) != len(summary_choices) or summary != actual:
                raise ValueError("Indiana district totals disagree with county rows")
            results[key] = dict(
                key=key,
                office_type=kind,
                district=str(int(district)),
                source_id=str(office_id),
                choices=list(choices.values()),
                locals=locals,
                published=published.isoformat(),
                progress=0.0,
                certified=settings.get("Certified") == "T",
            )
    return results


def parse_texas(html):
    # Ignore any unfinished final table before the HTML parser repairs it.
    end = html.lower().rfind("</table>")
    if end < 0:
        raise ValueError("Texas results tables missing")
    soup = BeautifulSoup(html[: end + 8], "html.parser")
    text = soup.get_text(" ", strip=True)
    if "2026 NOVEMBER GENERAL ELECTION" not in text or "Tuesday, November 3, 2026" not in text:
        raise ValueError("wrong Texas election date/stage")
    update = re.search(r"Updated\s+(\d{2}/\d{2}/2026\s+\d{1,2}:\d{2}\s+[AP]M)", text)
    if not update:
        raise ValueError("Texas publication time missing")
    published = datetime.strptime(update[1], "%m/%d/%Y %I:%M %p").replace(tzinfo=ZoneInfo("America/Chicago")).isoformat()
    results = {}
    for heading in soup.select("div.election"):
        label = heading.get_text(" ", strip=True)
        match = re.fullmatch(r"STATE (REPRESENTATIVE|SENATOR),?\s+DISTRICT\s+(\d+)", label)
        if not match:
            continue
        kind = "STATE_LEG_LOWER" if match[1] == "REPRESENTATIVE" else "STATE_LEG_UPPER"
        key = f"{kind}:{int(match[2])}"
        table = heading.find_next("table", class_="election")
        progress = heading.find_next("div", class_="polling")
        if table is None:
            raise ValueError("Texas contest table missing")
        choices = []
        incomplete = False
        for tr in table.select("tr"):
            cells = [tr.find("td", class_=kind) for kind in ("party", "candidate", "ballot")]
            if not any(cells):
                continue  # headings and the published total/footer
            if any(c is None for c in cells):
                incomplete = True
                break
            p = party(cells[0].get_text(" ", strip=True))
            name = re.sub(r"\s*\(I\)\s*$", "", cells[1].get_text(" ", strip=True)).strip()
            raw = cells[2].get_text(" ", strip=True).replace(",", "")
            if not raw:
                continue  # not a count of zero
            if not raw.isdigit():
                raise ValueError("invalid Texas votes")
            choices.append(dict(key=name_key(name) + "|" + p, name=name, party=p, votes=int(raw)))
        # The public export can end mid-table. Only closed, complete contest
        # tables are eligible; an incomplete trailing district is not a zero.
        if incomplete or not choices:
            continue
        if key in results:
            raise ValueError("duplicate Texas district")
        percent = re.search(r"(\d+(?:\.\d+)?)%", progress.get_text() if progress else "")
        results[key] = dict(
            key=key,
            office_type=kind,
            district=str(int(match[2])),
            source_id=label,
            choices=choices,
            locals={},
            progress=float(percent[1]) / 100 if percent else 0.0,
            published=published,
            certified=False,
        )
    if not results:
        raise ValueError("Texas legislative results missing")
    return results


def records(contest, binding, when):
    published = datetime.fromisoformat(contest["published"])
    if published.tzinfo is None or published > when + timedelta(minutes=10):
        raise ValueError("invalid official publication time")
    if not math.isfinite(contest["progress"]) or not 0 <= contest["progress"] <= 1:
        raise ValueError("invalid official progress")
    if contest["source_id"] != binding["source_id"] or contest["office_type"] != binding["office_type"] or contest["district"] != binding["district"]:
        raise ValueError("official legislative contest identity changed")
    expected = binding["choices"]
    source = contest["choices"]
    if {c["key"] for c in source} != set(expected) or len(source) != len(expected):
        raise ValueError("official legislative roster changed")

    def convert(choices, unit):
        seen = set()
        total = sum(c["votes"] for c in choices)
        out = []
        for c in choices:
            b = expected.get(c["key"])
            if not b or c["name"] != b["source_name"] or c["party"] != b["source_party"] or c["key"] in seen:
                raise ValueError("official legislative choice changed")
            seen.add(c["key"])
            out.append(
                RaceResultRecord(
                    b["db_name"],
                    unit,
                    c["votes"],
                    c["votes"] / total if total else 0,
                    contest.get("local_progress", {}).get(unit, contest["progress"]),
                    contest["certified"],
                    when,
                    REPORTING_BASIS_SOURCE_PROGRESS,
                    published.astimezone(timezone.utc),
                    b["candidate_id"],
                    f"official_legislative:{binding['state']}:{binding['source_id']}",
                )
            )
        # Missing local choices are unreported, not zero. Keep the entire unit out.
        return out if seen == set(expected) else []

    national = convert(source, None)
    if not any(r.votes for r in national):
        return None
    for unit, choices in contest["locals"].items():
        if unit in binding["units"]:
            national.extend(convert(choices, unit))
    return national


def permits_batch(race, rows):
    b = registry()["races"].get(str(race.id))
    national = [r for r in rows if r.county_fips is None]
    return bool(
        b
        and national
        and all(r.source_provider == f"official_legislative:{b['state']}:{b['source_id']}" for r in rows)
        and {r.candidate_id for r in national} == {c["candidate_id"] for c in b["choices"].values()}
    )


class OfficialLegislativeResultsProvider(ResultsProvider):
    GENERAL_ELECTION_READY = True

    def __init__(self, http_client=None):
        self._http_client = http_client
        self._owns_http_client = False
        self._cache = {}
        self._locks = {}
        self._failures = {}

    def state_legislative_states(self):
        data = registry()
        if getattr(self, '_coverage_registry', None) is not data:
            self._coverage_states = frozenset(b["fips"] for b in data["races"].values())
            self._coverage_registry = data
        return self._coverage_states

    def covers_state(self, fips):
        return fips in self.state_legislative_states()

    def covers_race(self, race):
        b = registry()["races"].get(str(race.id))
        return bool(
            b
            and race.election_type == ElectionType.GENERAL
            and str(race.election_date) == DAY
            and race.office.type in STATE_LEGISLATIVE_OFFICE_TYPES
            and b["fips"] == race.office.state_fips
            and b["office_type"] == race.office.type.value
            and b["district"] == district_key(race.office.district)
        )

    async def _get(self, url):
        if self._http_client is None:
            if not hasattr(self, '_client_init_lock'):
                self._client_init_lock = asyncio.Lock()
            async with self._client_init_lock:
                if self._http_client is None:
                    self._http_client = await asyncio.to_thread(httpx.AsyncClient, timeout=20, follow_redirects=False)
                    self._owns_http_client = True
        r = await self._http_client.get(url)
        r.raise_for_status()
        if len(r.content) > 20 * 1024 * 1024:
            raise ValueError("oversized legislative response")
        return r

    async def _state(self, state):
        async with self._locks.setdefault(state, asyncio.Lock()):
            if time.monotonic() < self._failures.get(state, 0):
                return None
            cached = self._cache.get(state)
            if cached and time.monotonic() - cached[0] < (600 if state == "MD" else 90):
                return cached[1:]
            try:
                if state == "IN":
                    from app.services.feed_decoder import decode_response
                    settings = await asyncio.to_thread(decode_response, await self._get(IN_BASE + "settings.json"))
                    version = root(settings)["VersionType"]
                    if not re.fullmatch(r"[A-Za-z0-9_-]+", version):
                        raise ValueError("invalid Indiana version")
                    data = await asyncio.gather(*(self._get(IN_BASE + f"OffCatC_{category}_{version}.json") for category in ("1018", "1040")))
                    upper, lower = await asyncio.gather(*(asyncio.to_thread(decode_response, response) for response in data))
                    value = await asyncio.to_thread(parse_indiana, settings, {"STATE_LEG_UPPER": upper, "STATE_LEG_LOWER": lower})
                elif state == "TX":
                    value = await asyncio.to_thread(parse_texas, (await self._get(TX_URL)).text)
                elif state == "MD":
                    pages = await asyncio.gather(*(self._get(MD_BASE + f"gen_results_2026_{n}.html") for n in (5, 6)))
                    semaphore = asyncio.Semaphore(3)

                    async def local(unit, source):
                        if not source["url"].startswith(MD_BASE + "gen_results_2026_by_county_"):
                            raise ValueError("invalid Maryland county URL")
                        async with semaphore:
                            return unit, (source["name"], (await self._get(source["url"])).text)

                    locals = await asyncio.gather(*(local(u, b) for u, b in registry().get("local_sources", {}).get("MD", {}).items()), return_exceptions=True)
                    valid = []
                    for local_result in locals:
                        if isinstance(local_result, Exception):
                            import logging

                            logging.getLogger(__name__).warning("Maryland county refresh failed: %s", type(local_result).__name__)
                        else:
                            valid.append(local_result)
                    value = await asyncio.to_thread(parse_maryland, [p.text for p in pages], dict(valid))
                else:
                    return None
                from datetime import timezone

                if cached:
                    for key, contest in value.items():
                        prior = cached[1].get(key)
                        if prior and datetime.fromisoformat(contest["published"]) < datetime.fromisoformat(prior["published"]):
                            raise ValueError("official publication time regressed")
                when = datetime.now(timezone.utc)
                self._cache[state] = (time.monotonic(), value, when)
                return value, when
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                self._failures[state] = time.monotonic() + 30
                raise

    async def fetch_results(self, race):
        if not self.covers_race(race):
            return None
        b = registry()["races"][str(race.id)]
        if b["fips"] != race.office.state_fips or b["office_type"] != race.office.type.value:
            return None
        data = await self._state(b["state"])
        if not data:
            return None
        contest = data[0].get(b["key"])
        return records(contest, b, data[1]) if contest else None
