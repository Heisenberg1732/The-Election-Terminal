"""Official protocol captured November 9; future runoff tests are synthetic.

No test writes vote totals into the production database or static map files.
"""

import asyncio
from copy import deepcopy
from datetime import date, datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace as Obj

import httpx
import pytest

from app.models.election import OfficeType, ElectionType
from app.services import louisiana_results as la
from app.services.live_priority import LivePriorityResultsProvider
from app.services.results_provider import CompositeResultsProvider, ResultsProvider

FIXTURE = json.loads((Path(__file__).parent / "fixtures/louisiana_house5_20261103.json").read_text())


def race():
    return Obj(
        id=10030,
        election_date=date(2026, 12, 12),
        election_type=ElectionType.GENERAL,
        office=Obj(state_fips="22", type=OfficeType.HOUSE, district="05"),
        candidates=[Obj(id=1, name="Gabe Firment", party="REP", withdrawn=False), Obj(id=2, name="Patricia Moore", party="DEM", withdrawn=False)],
    )


def source(official="0"):
    """Synthetic future transport fixture, using the observed public schema."""
    contest = deepcopy(FIXTURE["contest"])
    contest["Choice"] = [x for x in contest["Choice"] if x["ID"] in {"125503", "128703"}]
    result = dict(
        ID=contest["ID"], PrecinctsExpected="10", PrecinctsReporting="10", Choice=[dict(ID="125503", VoteTotal="600", Outcome="Elected"), dict(ID="128703", VoteTotal="400", Outcome="Defeated")]
    )
    return {
        "ElectionDates.htm": {
            "Dates": {"DefaultElectionDate": "11/03/2026", "Date": [dict(ElectionDate="11/03/2026", ResultsOfficial="1"), dict(ElectionDate="12/12/2026", ResultsOfficial=official)]}
        },
        "20261212/RacesCandidates_Multiparish.htm": {"Races": {"Race": [contest]}},
        "20261212/Votes_Multiparish.htm": {"Races": {"Race": [result]}},
        "20261212/ParishesInElection.htm": {"ParishesInElection": {"Parish": [{"ParishValue": "1"}]}},
        "20261212/VotesParish/Votes_01.htm": {"Races": {"Race": [result]}},
    }


def transport(data, requests):
    def respond(req):
        blob = req.url.params["blob"]
        requests.append(blob)
        return httpx.Response(200, json=data[blob]) if blob in data else httpx.Response(404)

    return httpx.MockTransport(respond)


def test_real_november_json_choices_and_votes_parse_without_claiming_runoff_results():
    r = race()
    r.election_date = date(2026, 11, 3)
    r.candidates = []
    for i, choice in enumerate(FIXTURE["contest"]["Choice"]):
        name, party = la.choice_identity(choice["Desc"])
        r.candidates.append(Obj(id=i, name=name, party=party, withdrawn=False))
    mapped = la.candidate_map(FIXTURE["contest"], r)
    rows = la.records_for(FIXTURE["result"], mapped, False, datetime.now(timezone.utc))
    assert len(rows) == 9 and sum(x.votes for x in rows) > 0
    assert not any(x.is_final for x in rows)
    assert la.match_contest([FIXTURE["contest"]], r) == FIXTURE["contest"]


@pytest.mark.asyncio
async def test_exact_december_date_real_parish_fips_and_no_premature_certification():
    requests = []
    async with httpx.AsyncClient(transport=transport(source(), requests)) as http:
        provider = la.LouisianaResultsProvider(http)
        rows = await provider.fetch_results(race())
        assert [(r.candidate_id, r.votes) for r in rows if r.county_fips is None] == [(1, 600), (2, 400)]
        assert {r.county_fips for r in rows} == {None, "22001"}
        assert all(r.pct_reporting == 1 and not r.is_final for r in rows)
        assert not any("20261103/" in path for path in requests)
        await provider.aclose()
        assert not http.is_closed


@pytest.mark.asyncio
async def test_future_date_absent_does_not_fetch_default_election_or_change_data():
    data = source()
    data["ElectionDates.htm"]["Dates"]["Date"].pop()
    requests = []
    async with httpx.AsyncClient(transport=transport(data, requests)) as http:
        provider = la.LouisianaResultsProvider(http)
        assert await provider.fetch_results(race()) is None
        assert requests == ["ElectionDates.htm"]


@pytest.mark.asyncio
async def test_unpublished_count_or_missing_parish_keeps_national_result():
    for filename, expected in [("20261212/Votes_Multiparish.htm", 0), ("20261212/VotesParish/Votes_01.htm", 2)]:
        data = source()
        del data[filename]
        async with httpx.AsyncClient(transport=transport(data, [])) as http:
            rows = await la.LouisianaResultsProvider(http).fetch_results(race())
            assert len(rows or []) == expected


@pytest.mark.asyncio
async def test_source_official_flag_and_candidate_roster_guard():
    data = source("1")
    async with httpx.AsyncClient(transport=transport(data, [])) as http:
        provider = la.LouisianaResultsProvider(http)
        assert all(r.is_final for r in await provider.fetch_results(race()))
        changed = race()
        changed.candidates[0].name = "Someone Else"
        with pytest.raises(ValueError, match="roster"):
            await provider.fetch_results(changed)


def test_ambiguous_contests_malformed_counts_and_unknown_dates_are_rejected():
    with pytest.raises(ValueError, match="Ambiguous"):
        la.match_contest([FIXTURE["contest"]] * 2, race())
    for count in ["-1", "1.5", "nan", "Infinity", None]:
        with pytest.raises(ValueError):
            la.number(count)
    r = race()
    r.election_date = None
    assert not la.LouisianaResultsProvider().covers_race(r)


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_pin_shared_request_forever():
    gate = asyncio.Event()
    requests = []

    async def respond(req):
        requests.append(req)
        await gate.wait()
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        provider = la.LouisianaResultsProvider(http)
        caller = asyncio.create_task(provider._get("test", ttl=0))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        gate.set()
        await asyncio.gather(*list(provider._pending.values()))
        await asyncio.sleep(0)
        assert not provider._pending
        assert await provider._get("test", ttl=0) == {"ok": True} and len(requests) == 2
        await provider.aclose()


@pytest.mark.asyncio
async def test_december_runoff_reaches_native_provider_immediately_through_live_priority():
    class Forbidden(ResultsProvider):
        async def fetch_results(self, r):
            raise AssertionError("November secondary must not serve December")

    async with httpx.AsyncClient(transport=transport(source(), [])) as http:
        primary = CompositeResultsProvider([la.LouisianaResultsProvider(http)])
        provider = LivePriorityResultsProvider(primary, Forbidden(), http)
        try:
            rows = await provider.fetch_results(race())
            assert rows and sum(r.votes for r in rows if r.county_fips is None) == 1000
            assert not provider._workers
        finally:
            await provider.aclose()
