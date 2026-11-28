"""Isolated transport, reconciliation, geographic exclusion and publish tests."""
import asyncio
import copy
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.services import israel_civicapi as civic
from app.services import israel_cec_sources as sources
from ingestion import build_israel_election_results as builder

NOW = datetime(2026, 10, 28, 3, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clear_cooldowns():
    civic._cooldowns.clear()
    yield
    civic._cooldowns.clear()


def candidate(party, votes):
    return {"party": party, "name": f"Leader {party}", "votes": votes}


def payload():
    return {"country": "IL", "election_name": "Israel Knesset", "election_type": "Parliament", "election_scope": "General",
        "election_date": "2026-10-27T05:00:00Z", "test_data": False, "is_disputed": False, "round": 1,
        "last_updated": NOW.isoformat(), "percent_reporting": 35.2,
        "candidates": [candidate("Likud", 70), candidate("Yashar", 30)],
        "region_results": {
            "a": {"name": "A", "candidates": [candidate("Likud", 40), candidate("Yashar", 10)]},
            "b": {"name": "B", "candidates": [candidate("Likud", 20), candidate("Yashar", 10)]},
            "c": {"name": "C", "candidates": [candidate("Likud", 8), candidate("Yashar", 8)]},
        }}


MAPPING = {"a": {"shapeId": "ISR-3055", "reason": "matched"},
           "b": {"shapeId": None, "reason": "ambiguousRegion"},
           "c": {"shapeId": None, "reason": "outsideFootprint"}}


def summary():
    return civic.parse_summary(payload(), MAPPING, NOW)


def test_regional_totals_reconcile_without_distributing_unplaced_votes():
    result = summary()
    assert result.valid_votes == 100
    assert result.votes_by_party_name == {"Likud": 70, "Yashar": 30}
    assert result.geographic_districts[0]["votesByParty"] == {"Likud": 40, "Yashar": 10}
    assert result.geographic_districts[0]["regionsReporting"] == 1
    assert result.localities_reporting is result.votes_cast is result.disqualified is None
    assert result.geographic_coverage["buckets"] == {"assigned": 50, "ambiguousRegion": 30, "outsideFootprint": 16, "unmappedRegion": 0, "nationalOnly": 4}
    assert sum(result.geographic_coverage["buckets"].values()) == result.valid_votes
    assert sources.with_party_names(result, "") is result
    output = builder.build_results_json("", result)
    assert sum(p["votes"] for p in output["parties"]) == 100
    assert output["districts"][0]["name"] == "Central"
    assert output["turnout"]["votesCast"] is None
    assert output["turnout"]["percentReporting"] == 35.2


@pytest.mark.parametrize("change", [
    {"test_data": True}, {"test_data": None}, {"country": "US"}, {"is_disputed": True},
    {"election_date": "2022-11-01T05:00:00Z"}, {"round": 2},
    {"last_updated": (NOW - timedelta(minutes=21)).isoformat()},
    {"last_updated": (NOW + timedelta(minutes=5)).isoformat()}, {"last_updated": "nonsense"},
    {"percent_reporting": -1}, {"percent_reporting": float("nan")}, {"region_results": {}},
])
def test_wrong_election_tests_stale_and_invalid_payloads_never_publish(change):
    with pytest.raises((civic.CecSchemaError, ValueError)):
        civic.parse_summary({**payload(), **change}, MAPPING, NOW)


@pytest.mark.parametrize("mode", ["negative", "boolean", "duplicate_party", "duplicate_region", "excess", "unknown_party"])
def test_malformed_counts_and_incoherent_snapshots_are_rejected(mode):
    data = payload()
    if mode in ("negative", "boolean"):
        data["candidates"][0]["votes"] = -1 if mode == "negative" else True
    elif mode == "duplicate_party":
        data["candidates"].append(candidate("Likud", 1))
    elif mode == "duplicate_region":
        data["region_results"]["duplicate"] = copy.deepcopy(data["region_results"]["a"])
    elif mode == "excess":
        data["region_results"]["a"]["candidates"][0]["votes"] = 80
    else:
        data["region_results"]["a"]["candidates"].append(candidate("Unexpected", 1))
    with pytest.raises(civic.CecSchemaError):
        civic.parse_summary(data, MAPPING, NOW)


def topology():
    return {"type": "Topology", "transform": {"scale": [1, 1], "translate": [0, 0]},
        "arcs": [[[0, 0], [10, 0], [0, 10], [-10, 0], [0, -10]],
                 [[5, 0], [10, 0], [0, 10], [-10, 0], [0, -10]],
                 [[30, 0], [10, 0], [0, 10], [-10, 0], [0, -10]]],
        "objects": {"regions": {"type": "GeometryCollection", "geometries": [
            {"type": "Polygon", "arcs": [[0]], "properties": {"name": "A"}},
            {"type": "Polygon", "arcs": [[1]], "properties": {"name": "B"}},
            {"type": "MultiPolygon", "arcs": [[[-3]]], "properties": {"name": "C"}},
        ]}}}


def districts():
    return {"features": [{"id": id_, "geometry": {"type": "Polygon", "coordinates": [[[x, 0], [x+10, 0], [x+10, 10], [x, 10], [x, 0]]]}}
        for x, id_ in [(0, "ISR-3055"), (10, "ISR-3057")]]}


def test_topojson_geography_matches_whole_regions_and_excludes_boundary_crossings():
    mapping = civic.map_regions(topology(), districts())
    assert mapping["a"]["shapeId"] == "ISR-3055"
    assert mapping["b"]["shapeId"] is None and mapping["b"]["reason"] == "ambiguousRegion"
    assert mapping["c"]["shapeId"] is None and mapping["c"]["reason"] == "outsideFootprint"


def test_transport_reuses_geography_cache_and_rejects_failed_or_html_responses(monkeypatch, tmp_path):
    monkeypatch.setattr(civic, "CACHE_PATH", tmp_path / "cache.json")
    path = tmp_path / "districts.json"
    path.write_text(json.dumps(districts()))
    monkeypatch.setattr(civic, "DISTRICTS_PATH", path)
    calls = []
    data = payload()
    data["last_updated"] = datetime.now(timezone.utc).isoformat()
    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(200, json=topology() if str(request.url) == civic.MAP_URL else data)
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            first = await civic.fetch_summary(client=client)
            second = await civic.fetch_summary(client=client)
            assert first.valid_votes == second.valid_votes == 100
        for status, body in [(403, "denied"), (200, "<html>challenge</html>")]:
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(status, text=body))) as client:
                with pytest.raises((httpx.HTTPError, ValueError)):
                    await civic.fetch_summary(client=client)
    asyncio.run(run())
    assert calls.count(civic.MAP_URL) == 1 and calls.count(civic.RACE_URL) == 2


def test_collector_selects_civic_and_outage_preserves_counts(monkeypatch, tmp_path):
    current = summary()
    async def present(*args):
        return current
    async def absent(*args):
        return None
    monkeypatch.setattr(sources.civic, "fetch_summary", present)
    monkeypatch.setattr(sources.cec, "fetch_live_national_summary", absent)
    monkeypatch.setattr(sources, "fetch_website_summary", absent)
    monkeypatch.setattr(sources.imp, "load_manual_summary", lambda *args: None)
    monkeypatch.setattr(sources, "load_relay_summary", lambda *args: None)
    monkeypatch.setattr(builder, "STATIC_DATA_DIR", tmp_path)
    monkeypatch.setattr(builder, "CEC_ROSTER_CACHE", tmp_path / "roster.json")
    monkeypatch.setattr(builder.client, "fetch", lambda: None)
    monkeypatch.setattr(builder, "photo_for", lambda name: None)
    monkeypatch.setattr(builder, "with_call_characterization", lambda data, previous: data)
    for name in ("israel_regions.geojson", "israel_country.geojson"):
        (tmp_path / name).write_text('{"features": []}')
    previous = {"electionDate": "2026-10-27", "electorate": 1000, "parties": [{"name": "Likud", "votes": 60, "leader": "Known leader", "color": "#0038B8"}]}
    (tmp_path / "israel_election_results.json").write_text(json.dumps(previous))
    fresh = asyncio.run(builder.build_and_write_all())
    assert fresh["sources"]["civicapi"] and not fresh["sources"]["cec"]
    assert fresh["parties"][0]["color"] == "#0038B8" and fresh["parties"][0]["leader"] == "Known leader"
    assert fresh["parties"][1]["leader"] == "Leader Yashar"
    assert sum(p["votes"] for p in fresh["parties"]) == 100
    assert fresh["turnout"]["eligibleVoters"] == 1000
    # A cumulative batch changes the district leader. Rebuild the actual output
    # file, rather than merely exercising the parser or adding totals together.
    next_data = payload()
    next_data["last_updated"] = (NOW + timedelta(minutes=1)).isoformat()
    next_data["candidates"][1]["votes"] += 100
    next_data["region_results"]["a"]["candidates"][1]["votes"] += 100
    current = civic.parse_summary(next_data, MAPPING, NOW + timedelta(minutes=1))
    updated = asyncio.run(builder.build_and_write_all())
    assert updated["turnout"]["validVotes"] == 200
    assert updated["districts"][0]["totalVotes"] == 150
    assert updated["districts"][0]["votesByParty"] == {"Likud": 40, "Yashar": 110}
    assert updated["districts"][0]["leadingParty"] == "Yashar"
    assert json.loads((tmp_path / "israel_election_results.json").read_text())["districts"] == updated["districts"]
    # A national-only increment must not be painted in an arbitrary district.
    next_data["last_updated"] = (NOW + timedelta(minutes=2)).isoformat()
    next_data["candidates"][0]["votes"] += 10
    current = civic.parse_summary(next_data, MAPPING, NOW + timedelta(minutes=2))
    updated_national = asyncio.run(builder.build_and_write_all())
    assert updated_national["turnout"]["validVotes"] == 210
    assert updated_national["districts"] == updated["districts"]
    assert updated_national["districtCoverage"]["buckets"]["nationalOnly"] == 14
    current = summary()  # a delayed old response cannot roll back the new batch
    delayed = asyncio.run(builder.build_and_write_all())
    assert delayed["turnout"]["validVotes"] == 210
    assert delayed["districts"] == updated["districts"]
    monkeypatch.setattr(sources.civic, "fetch_summary", absent)
    stale = asyncio.run(builder.build_and_write_all())
    assert stale["parties"] == updated_national["parties"] and stale["districts"] == updated["districts"]
    assert stale["districtCoverage"]["stale"] and stale["sources"]["cecSourceInfo"]["stale"]
    assert stale["callCharacterization"] is None


def test_civic_cannot_replace_a_newer_published_source():
    previous = {"sources": {"cecSourceInfo": {"asOf": (NOW + timedelta(minutes=1)).isoformat()}}}
    assert sources.older_than_published(summary(), previous)


def test_rate_limited_source_is_not_polled_again_before_retry_after():
    calls = []
    def respond(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "3600"})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with pytest.raises(httpx.HTTPStatusError):
                await civic.get_json(client, civic.RACE_URL)
            with pytest.raises(civic.CecSchemaError, match="Retry-After"):
                await civic.get_json(client, civic.RACE_URL)
    asyncio.run(run())
    assert len(calls) == 1
