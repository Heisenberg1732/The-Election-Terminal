"""Free, date-scoped Louisiana SOS returns, including December 2026 runoffs.

Protocol verified 2026-11-09 from the public GraphicalConfig/graphicalresults
scripts and November's actual JSON. December files are not published yet.
The requested date must appear in ElectionDates.htm. Never use its default
election, November bindings, historical vote counts, or computed parish totals.
"""

from __future__ import annotations

import asyncio
import csv
from datetime import date, datetime, timezone
from pathlib import Path
import re
import time

import httpx

from app.models.election import OfficeType
from app.services.results_provider import ResultsProvider, RaceResultRecord, REPORTING_BASIS_PRECINCTS, REPORTING_BASIS_UNKNOWN

BASE = "https://voterportal.sos.la.gov/ElectionResults/ElectionResults/Data"
CROSSWALK = Path(__file__).resolve().parents[2] / "ingestion/louisiana_parish_codes.csv"


def items(value):
    return [] if value is None else value if isinstance(value, list) else [value]


def number(value):
    text = str(value).replace(",", "").strip()
    if not re.fullmatch(r"\d+", text):
        raise ValueError("Louisiana source count is not a nonnegative integer")
    return int(text)


def key(name):
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def choice_identity(label):
    match = re.fullmatch(r"(.*?)\s*\(([^)]+)\)\s*", label)
    if not match:
        raise ValueError("Louisiana candidate party suffix missing")
    name, party = match.groups()
    # "Gabe" Firment is a first name; Patricia "Pat" Moore has a nickname.
    if not name.lstrip().startswith('"'):
        name = re.sub(r'"[^"\n]+"', "", name)
    name = name.replace('"', "").strip()
    return key(name), {"NOPTY": "IND", "NO PARTY": "IND"}.get(party.upper(), party.upper())


def match_contest(rows, race):
    patterns = {
        OfficeType.HOUSE: r"u\.?\s*s\.?\s*representative\b.*?(\d+)(?:st|nd|rd|th)?\s+congressional\s+district",
        OfficeType.STATE_LEG_UPPER: r"state\s+senator\b.*?(\d+)(?:st|nd|rd|th)?\s+senatorial\s+district",
    }
    pattern = patterns.get(race.office.type)
    if pattern is None:
        return None
    matches = []
    for row in rows:
        found = re.search(pattern, row.get("SpecificTitle", ""), re.I)
        if found and int(found[1]) == int(race.office.district or "0"):
            matches.append(row)
    if len(matches) > 1:
        raise ValueError("Ambiguous Louisiana contest")
    return matches[0] if matches else None


def candidate_map(contest, race):
    active = [c for c in race.candidates if not c.withdrawn]
    mapped = {}
    for choice in items(contest.get("Choice")):
        name, party = choice_identity(choice["Desc"])
        matches = [c for c in active if key(c.name) == name and str(c.party).upper() == party]
        if len(matches) != 1 or str(choice["ID"]) in mapped or any(c.id == matches[0].id for c in mapped.values()):
            raise ValueError("Louisiana roster differs from the current race; review needed")
        mapped[str(choice["ID"])] = matches[0]
    if len(mapped) != len(active) or not mapped:
        raise ValueError("Incomplete Louisiana candidate mapping")
    return mapped


def records_for(result, mapped, official, now, county_fips=None):
    choices = items(result.get("Choice"))
    if len(choices) != len(mapped) or {str(c["ID"]) for c in choices} != set(mapped):
        raise ValueError("Louisiana result choices differ from the verified roster")
    totals = {str(c["ID"]): number(c["VoteTotal"]) for c in choices}
    total = sum(totals.values())
    if not total:
        return []
    expected, reporting = number(result["PrecinctsExpected"]), number(result["PrecinctsReporting"])
    if reporting > expected:
        raise ValueError("Louisiana precincts exceed expected precincts")
    progress = reporting / expected if expected else 0.0
    basis = REPORTING_BASIS_PRECINCTS if expected else REPORTING_BASIS_UNKNOWN
    return [
        RaceResultRecord(
            candidate_external_id=mapped[cid].name,
            candidate_id=mapped[cid].id,
            county_fips=county_fips,
            votes=votes,
            vote_pct=votes / total,
            pct_reporting=progress,
            is_final=official,
            timestamp=now,
            reporting_basis=basis,
            source_provider="LouisianaSOS",
        )
        for cid, votes in totals.items()
    ]


class LouisianaResultsProvider(ResultsProvider):
    GENERAL_ELECTION_READY = True
    STATE_FIPS_COVERAGE = frozenset({"22"})

    def __init__(self, http_client=None):
        self._http_client = http_client
        self._owns_http_client = False
        self._cache, self._pending = {}, {}
        self._slots = asyncio.Semaphore(4)
        with CROSSWALK.open(encoding="utf-8", newline="") as file:
            self._parishes = {r["source_code"]: r["county_fips"] for r in csv.DictReader(file)}
        if len(self._parishes) != 64:
            raise ValueError("Louisiana parish crosswalk incomplete")

    def _client(self):
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=12)
            self._owns_http_client = True
        return self._http_client

    def covers_race(self, race):
        return (
            race.office.state_fips == "22"
            and race.election_date is not None
            and race.election_date >= date(2026, 12, 12)
            # U.S. House, and a State Senate special election (District 14 on 12 December 2026); regular legislative seats are not verified.
            and (race.office.type == OfficeType.HOUSE or (race.office.type == OfficeType.STATE_LEG_UPPER and race.is_special))
        )

    def state_legislative_states(self):
        return self.STATE_FIPS_COVERAGE                  # without this the live updater never polls a Louisiana legislative race

    async def _get(self, blob, ttl=20):
        cached = self._cache.get(blob)
        if cached and time.monotonic() - cached[0] < ttl:
            return cached[1]
        if blob in self._pending:
            return await asyncio.shield(self._pending[blob])

        async def read():
            async with self._slots:
                response = await (await self._ready_client()).get(BASE, params={"blob": blob})
                if response.status_code == 404:
                    data = None
                else:
                    response.raise_for_status()
                    data = response.json()
                    if not isinstance(data, dict):
                        raise ValueError("Louisiana JSON document malformed")
                self._cache[blob] = time.monotonic(), data
                return data

        task = asyncio.create_task(read())
        self._pending[blob] = task

        def finished(done):
            if self._pending.get(blob) is done:
                self._pending.pop(blob, None)
            # A caller can be cancelled while the shared HTTP request finishes.
            # Retrieve an error even when no callers remain, and allow TTL refresh.
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def aclose(self):
        tasks = list(self._pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._pending.clear()
        await super().aclose()

    async def fetch_results(self, race):
        if not self.covers_race(race):
            return None
        dates = await self._get("ElectionDates.htm", 300)
        entries = items((dates or {}).get("Dates", {}).get("Date"))
        selected = [r for r in entries if datetime.strptime(r["ElectionDate"], "%m/%d/%Y").date() == race.election_date]
        if len(selected) != 1:
            return None  # future files not released; never select the default election
        folder = race.election_date.strftime("%Y%m%d") + "/"
        meta, votes = await asyncio.gather(self._get(folder + "RacesCandidates_Multiparish.htm", 60), self._get(folder + "Votes_Multiparish.htm"))
        if not meta or not votes:
            return None
        contest = match_contest(items(meta["Races"].get("Race")), race)
        if contest is None:
            return None
        mapped = candidate_map(contest, race)
        results = [r for r in items(votes["Races"].get("Race")) if str(r["ID"]) == str(contest["ID"])]
        if len(results) != 1:
            return None
        now = datetime.now(timezone.utc)
        official = str(selected[0].get("ResultsOfficial")) == "1"
        records = records_for(results[0], mapped, official, now)
        if not records:
            return None
        # Per-parish totals are real source rows, not allocations of the total.
        try:
            parish_index = await self._get(folder + "ParishesInElection.htm", 60)
        except (httpx.HTTPError, ValueError, KeyError):
            return records  # local metadata failure must not suppress real totals
        parishes = items((parish_index or {}).get("ParishesInElection", {}).get("Parish"))

        async def local(row):
            code = str(row["ParishValue"]).zfill(2)
            if code not in self._parishes:
                return []
            try:
                data = await self._get(folder + f"VotesParish/Votes_{code}.htm", 60)
                matches = [r for r in items((data or {}).get("Races", {}).get("Race")) if str(r["ID"]) == str(contest["ID"])]
                return records_for(matches[0], mapped, official, now, self._parishes[code]) if len(matches) == 1 else []
            except (httpx.HTTPError, ValueError, KeyError):
                return []  # retain nationwide result and last-good local snapshots

        # A slow parish must not hold the district total past the live updater's
        # request deadline. Completed parish rows are still useful; subsequent
        # cycles reuse shared cached documents and catch up on the others.
        tasks = [asyncio.create_task(local(p)) for p in parishes]
        if tasks:
            try:
                done, _ = await asyncio.wait(tasks, timeout=6)
                for task in done:
                    records.extend(task.result())
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        return records
