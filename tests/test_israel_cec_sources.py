"""Transport/fallback integration using synthetic exports, never live election data."""
import asyncio
import io
import json
from dataclasses import replace

import httpx
import pytest
from openpyxl import Workbook

from app.services import israel_cec_client as cec
from app.services import israel_cec_sources as sources
from ingestion import israel_cec_import as imp

HEADER = "שם ישוב,סמל ישוב,בזב,מצביעים,פסולים,כשרים,מחל,דרך\n"
CSV = HEADER + "עיר א,1,100,80,2,78,50,28\n"
WIKI = """=== Submitted parties ===
{| class="wikitable"
|-
| [[Likud]]
| {{Script/Hebrew|מחל}}
|-
| [[Yashar]]
| {{Script/Hebrew|דרך}}
|}
=== Next ===
"""


@pytest.fixture(autouse=True)
def isolated_sources(monkeypatch, tmp_path):
    async def no_civic(*args):
        return None
    monkeypatch.setattr(sources.civic, "fetch_summary", no_civic)
    sources._cooldowns.clear()
    monkeypatch.setattr(sources, "CONFIG", tmp_path / "sources.json")
    monkeypatch.setattr(imp, "MANUAL_DIR", tmp_path / "manual")
    monkeypatch.delenv("ISRAEL_CEC_EXPORT_URLS", raising=False)
    yield
    sources._cooldowns.clear()


def run_with_client(function, handler, *args):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await function(*args, client=client)
    return asyncio.run(run())


def resource(number=26, grain="יישובים", active=False):
    return {"id": "local", "name": f"תוצאות האמת של הבחירות לכנסת ה-{number} לפי {grain}",
            "datastore_active": active, "url": "https://data.gov.il/download/results.csv"}


def test_ckan_uses_direct_export_when_datastore_is_disabled():
    def handler(request):
        if request.url.path.endswith("package_show"):
            return httpx.Response(200, json={"success": True, "result": {"resources": [resource()] if request.url.params["id"] == "votes-knesset" else []}})
        return httpx.Response(200, content=CSV.encode(), headers={"content-type": "text/csv"})
    summary = run_with_client(sources.fetch_ckan_summary, handler, 26)
    assert summary.valid_votes == 78 and summary.source_info["method"] == "ckan_export"
    assert sources.with_party_names(summary, WIKI).votes_by_party_name == {"Likud": 50, "Yashar": 28}


def test_compressed_government_responses_are_not_decompressed_twice():
    import gzip

    body = json.dumps({"success": True, "result": {"resources": []}}).encode()
    async def check(client):
        return await sources._api(client, "package_show", id="votes-knesset")
    result = run_with_client(check, lambda r: httpx.Response(200, content=gzip.compress(body), headers={"content-encoding": "gzip", "content-type": "application/json"}))
    assert result == {"resources": []}


def test_ckan_falls_back_from_blocked_datastore_to_official_export():
    calls = []
    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("package_show"):
            return httpx.Response(200, json={"success": True, "result": {"resources": [resource(active=True)] if request.url.params["id"] == "votes-knesset" else []}})
        if request.url.path.endswith("datastore_search"):
            return httpx.Response(403)
        return httpx.Response(200, content=CSV.encode())
    result = run_with_client(sources.fetch_ckan_summary, handler, 26)
    assert result.valid_votes == 78 and result.source_info["method"] == "ckan_export"
    assert any(p.endswith("datastore_search") for p in calls)


def test_resource_discovery_never_uses_old_or_prefix_matching_elections():
    assert sources.matching_resources([resource(25), resource(260)], 26) == []
    assert sources.matching_resources([resource(26, "ישובים")], 26)[0]["grain"] == "locality"


def test_datastore_detects_a_truncated_page():
    def handler(request):
        return httpx.Response(200, json={"success": True, "result": {"records": [{"x": 1}], "total": 2}})
    async def check(client):
        return await sources._datastore(client, "id")
    with pytest.raises(cec.CecSchemaError, match="incomplete"):
        run_with_client(check, handler)


def test_official_page_download_links_are_followed_without_guessing_paths():
    seen = []
    def handler(request):
        seen.append(str(request.url))
        if request.url.path.endswith("current.csv"):
            return httpx.Response(200, content=CSV.encode(), headers={"last-modified": "Tue, 27 Oct 2026 18:00:00 GMT"})
        return httpx.Response(200, text='<a href="https://media26.bechirot.gov.il/published/current.csv">Download</a>')
    summary = run_with_client(sources.fetch_website_summary, handler, 26)
    assert summary.valid_votes == 78 and summary.source_info["asOf"] == "2026-10-27T18:00:00+00:00"
    assert any("published/current.csv" in u for u in seen)


def test_html_challenge_in_place_of_export_is_rejected():
    sources.CONFIG.write_text(json.dumps({"election": 26, "exportUrls": ["https://media26.bechirot.gov.il/current.csv"]}))
    with pytest.raises(sources.SourceUnavailable, match="not a CSV"):
        run_with_client(sources.fetch_website_summary, lambda r: httpx.Response(200, text="<html>Access denied</html>"), 26)


def test_config_rejects_wrong_election_and_nonofficial_hosts():
    sources.CONFIG.write_text(json.dumps({"election": 25, "exportUrls": []}))
    with pytest.raises(cec.CecSchemaError, match="different election"):
        sources.configured_exports(26)
    sources.CONFIG.write_text(json.dumps({"election": 26, "exportUrls": ["https://votes25.bechirot.gov.il/expc.csv"]}))
    with pytest.raises(cec.CecSchemaError, match="different Knesset"):
        sources.configured_exports(26)
    assert not sources.official_url("https://data.gov.il.evil.example/export.csv")
    assert not sources.official_url("https://user:password@data.gov.il/export.csv")
    assert not sources.official_url("https://media26.bechirot.gov.il/expc.csv?\x00")


def test_redirect_cannot_escape_official_hosts_and_429_backs_off():
    hits = []
    def handler(request):
        hits.append(str(request.url))
        return httpx.Response(429, headers={"retry-after": "120"})
    async def check(client):
        for _ in range(2):
            with pytest.raises(sources.SourceUnavailable):
                await sources._get(client, "https://data.gov.il/test")
    run_with_client(check, handler)
    assert len(hits) == 1
    async def redirect(client):
        return await sources._get(client, "https://data.gov.il/redirect")
    with pytest.raises(sources.SourceUnavailable, match="left the official"):
        run_with_client(redirect, lambda r: httpx.Response(302, headers={"location": "http://127.0.0.1/private"}))


def test_xlsx_and_semicolon_csv_share_the_strict_parser():
    wb = Workbook()
    wb.active.append(HEADER.strip().split(","))
    wb.active.append(["עיר א", 1, 100, 80, 2, 78, 50, 28])
    output = io.BytesIO()
    wb.save(output)
    parsed = imp.parse_export_rows(imp.read_export_bytes(output.getvalue(), "export.xlsx"))
    assert parsed[0].valid_votes == 78
    assert imp.parse_export_rows(imp.read_export_bytes(CSV.replace(",", ";").encode()))[0].valid_votes == 78


def test_bad_station_cannot_be_hidden_by_another_station_in_the_same_locality():
    header = "שם ישוב,סמל ישוב,קלפי,בזב,מצביעים,פסולים,כשרים,מחל,דרך\n"
    bad = header + "עיר א,1,1,100,80,2,78,-50,128\nעיר א,1,2,100,80,2,78,70,8\n"
    with pytest.raises(cec.CecSchemaError, match="negative"):
        imp.parse_export_rows(imp.read_export_bytes(bad.encode()))


def test_blank_excel_station_id_is_not_interpreted_as_the_text_none():
    row = {cec.COL_LOCALITY_NAME: "עיר", cec.COL_LOCALITY_CODE: 1, imp.STATION_COLUMN: None,
        cec.COL_ELIGIBLE_VOTERS: 100, cec.COL_VOTES_CAST: 80, cec.COL_DISQUALIFIED: 2, cec.COL_VALID_VOTES: 78, "מחל": 78}
    with pytest.raises(cec.CecSchemaError, match="no station id"):
        imp.parse_export_rows([row])


def test_manifest_times_are_compared_as_instants_not_lexically(tmp_path):
    older, newer = tmp_path / "older.csv", tmp_path / "newer.csv"
    older.write_text(CSV, encoding="utf-8")
    newer.write_text(CSV, encoding="utf-8")
    (tmp_path / "manifest.json").write_text(json.dumps({"files": {
        older.name: {"election": 26, "asOf": "2026-10-28T03:00:00+03:00"},
        newer.name: {"election": 26, "asOf": "2026-10-28T01:00:00Z"}}}))
    assert imp.select_snapshot(tmp_path)[0] == newer


def test_browser_csv_capture_can_supply_local_returns_but_wrong_election_cannot(tmp_path):
    from ingestion import israel_cec_relay as relay

    relay.store({"url": "https://media26.bechirot.gov.il/files/expc.csv", "status": 200, "contentType": "text/csv", "body": CSV, "captureVerified": True}, tmp_path)
    summary = sources.load_relay_summary(26, tmp_path)
    assert summary.valid_votes == 78 and summary.source_info["method"] == "browser_capture"
    assert sources.load_relay_summary(25, tmp_path) is None


def test_old_unverified_relay_records_are_not_promoted(tmp_path):
    from ingestion import israel_cec_relay as relay

    relay.store({"url": "https://media26.bechirot.gov.il/files/expc.csv", "status": 200, "contentType": "text/csv", "body": CSV}, tmp_path)
    assert sources.load_relay_summary(26, tmp_path) is None


def test_explicit_registration_records_a_hash_and_election_without_faking_as_of(tmp_path):
    export = tmp_path / "download.csv"
    export.write_text(CSV, encoding="utf-8")
    directory = tmp_path / "registered"
    imp.register_snapshot(export, 26, "https://votes26.bechirot.gov.il/cityresults", directory=directory)
    summary = imp.load_manual_summary(WIKI, directory)
    assert summary.source_info["sha256"] and summary.source_info["electionVerified"]
    assert summary.source_info["asOf"] is None and summary.source_info["retrievedAt"]


def test_source_freshness_rejects_older_manual_returns_but_accepts_dated_corrections():
    base = sources._summary(imp.read_export_bytes(CSV.encode()), 26, {"method": "manual", "asOf": "2026-10-28T00:00:00Z", "sha256": "new"})
    previous = {"sources": {"cecSourceInfo": {"asOf": "2026-10-28T01:00:00Z", "sha256": "old"}}}
    assert sources.older_than_published(base, previous)
    later = replace(base, source_info={**base.source_info, "asOf": "2026-10-28T02:00:00Z"})
    assert not sources.older_than_published(later, previous)


def test_outage_keeps_national_and_district_votes_with_separate_freshness():
    from ingestion.build_israel_election_results import carry_last_good_counts, carry_last_good_districts

    previous = {"parties": [{"name": "Likud", "votes": 78}], "isLive": True,
        "sources": {"cecSourceInfo": {"election": 26, "asOf": "2026-10-28T01:00:00Z"}},
        "districts": [{"id": "ISR-3055", "votesByParty": {"Likud": 78}}], "districtCoverage": {"asOf": "2026-10-28T01:00:00Z"}}
    result = carry_last_good_counts({"parties": [], "districts": [], "sources": {}}, previous)
    result = carry_last_good_districts(result, previous)
    assert result["parties"] == previous["parties"] and result["districts"] == previous["districts"]
    assert result["sources"]["cecSourceInfo"]["stale"] and result["districtCoverage"]["stale"]


def test_registered_manual_export_works_when_both_online_routes_are_unavailable(monkeypatch, tmp_path):
    export = tmp_path / "export.csv"
    export.write_text(CSV, encoding="utf-8")
    manual = tmp_path / "manual"
    imp.register_snapshot(export, 26, "https://votes26.bechirot.gov.il/cityresults", directory=manual)
    monkeypatch.setattr(imp, "MANUAL_DIR", manual)
    monkeypatch.setattr(sources, "load_relay_summary", lambda n: None)
    async def blocked(*args):
        raise sources.SourceUnavailable("HTTP 403")
    monkeypatch.setattr(cec, "fetch_live_national_summary", blocked)
    monkeypatch.setattr(sources, "fetch_website_summary", blocked)
    result, attempts = asyncio.run(sources.collect(26, WIKI))
    assert result.votes_by_party_name == {"Likud": 50, "Yashar": 28}
    assert [a["status"] for a in attempts] == ["unavailable", "unavailable", "validated", "no_current_returns", "no_current_returns"]


def test_complete_builder_publishes_local_shading_and_keeps_it_during_outage(monkeypatch, tmp_path):
    from ingestion import build_israel_election_results as builder
    from ingestion import israel_locality_districts as geo

    summary = sources.with_party_names(sources._summary(imp.read_export_bytes(CSV.encode()), 26,
        {"method": "manual", "asOf": "2026-10-28T01:00:00Z", "manifest": True}), WIKI)
    async def available(*args):
        return summary, [{"method": "manual_export", "status": "validated"}]
    async def unavailable(*args):
        return None, [{"method": "government_open_data", "status": "unavailable"}]
    monkeypatch.setattr(sources, "collect", available)
    monkeypatch.setattr(builder, "STATIC_DATA_DIR", tmp_path)
    monkeypatch.setattr(builder, "CEC_ROSTER_CACHE", tmp_path / "roster.json")
    monkeypatch.setattr(builder.client, "fetch", lambda: WIKI)
    monkeypatch.setattr(builder, "photo_for", lambda name: None)
    monkeypatch.setattr(builder, "with_call_characterization", lambda data, previous: data)
    monkeypatch.setattr(builder, "add_district_progress", lambda data, baseline=None: data)       # the derived estimates and coalition sums are tested on their own
    monkeypatch.setattr(builder, "add_coalitions", lambda data: data)
    monkeypatch.setattr(builder, "_stale_draws", lambda data, previous=None: None)
    codes = tmp_path / "codes.json"
    codes.write_text(json.dumps({"vintage": "synthetic", "localities": {"1": {"shapeId": "ISR-3055"}}}))
    monkeypatch.setattr(geo, "CODES_PATH", codes)
    monkeypatch.setattr(geo, "OUT", tmp_path / "absent_name_table.json")
    for name in ("israel_regions.geojson", "israel_country.geojson"):
        (tmp_path / name).write_text('{"features": []}')
    fresh = asyncio.run(builder.build_and_write_all())
    assert fresh["districts"][0]["votesByParty"] == {"Likud": 50, "Yashar": 28}
    assert fresh["districtCoverage"]["assignedShare"] == 1
    assert sum(p["votes"] for p in fresh["parties"] if p.get("votes")) == 78
    monkeypatch.setattr(sources, "collect", unavailable)
    stale = asyncio.run(builder.build_and_write_all())
    assert stale["districts"] == fresh["districts"] and stale["parties"] == fresh["parties"]
    assert stale["districtCoverage"]["stale"] and stale["sources"]["cecSourceInfo"]["stale"]
    assert stale["callCharacterization"] is None


def test_no_source_outage_can_erase_a_previously_final_national_count():
    from ingestion.build_israel_election_results import carry_last_good_counts

    previous = {"parties": [{"name": "Likud", "votes": 78, "seats": 120}], "isFinal": True}
    result = carry_last_good_counts({"parties": [], "sources": {}, "isFinal": False}, previous)
    assert result["parties"] == previous["parties"] and result["isFinal"]


def test_pre_election_roster_survives_both_sources_failing_but_can_still_refresh():
    from ingestion.build_israel_election_results import carry_last_good_counts

    previous = {"parties": [{"name": "Likud", "votes": None, "leader": "Known leader"}], "isFinal": False}
    empty = carry_last_good_counts({"parties": [], "sources": {"wikipedia": False}}, previous)
    assert empty["parties"] == previous["parties"]
    current = {"parties": [{"name": "Likud", "votes": None, "leader": "Updated leader"}], "sources": {"wikipedia": True}}
    assert carry_last_good_counts(current, previous)["parties"][0]["leader"] == "Updated leader"


def test_partial_locality_export_never_becomes_the_national_electorate(monkeypatch):
    from ingestion import build_israel_election_results as builder

    summary = sources.with_party_names(sources._summary(imp.read_export_bytes(CSV.encode()), 26, {"method": "manual"}), WIKI)
    monkeypatch.setattr(builder.client, "parse_electorate", lambda text: 1000)
    results = builder.build_results_json(WIKI, summary)
    assert results["electorate"] == 1000
    assert results["turnout"]["eligibleVoters"] == 1000
    assert results["turnout"]["eligibleVotersReportingLocalities"] == 100
    assert results["invalidVotes"] == 2
    monkeypatch.setattr(builder.client, "parse_electorate", lambda text: None)
    unknown = builder.build_results_json(WIKI, summary)
    assert unknown["electorate"] is None and unknown["turnout"]["eligibleVoters"] is None


def test_wikipedia_bloc_fallback_does_not_silently_replace_party_shading():
    from ingestion.build_israel_election_results import carry_last_good_districts

    old = {"districts": [{"id": "ISR-3055", "votesByParty": {"Likud": 78}}], "districtCoverage": {"asOf": "2026-10-28T01:00:00Z"}}
    new = {"districts": [{"id": "ISR-3055", "votesByBloc": {"right_wing": 80}}]}
    result = carry_last_good_districts(new, old)
    assert result["districts"] == old["districts"] and result["districtCoverage"]["stale"]


def test_a_downloaded_official_file_with_more_votes_beats_an_older_dated_feed_snapshot():
    older_feed = sources._summary(imp.read_export_bytes(CSV.encode()), 26, {"method": "civicapi", "asOf": "2026-10-28T16:14:00Z", "sha256": "feed"})
    bigger = replace(older_feed, valid_votes=older_feed.valid_votes + 500, source_info={"method": "manual", "asOf": None, "retrievedAt": "2026-10-28T20:12:00Z", "sha256": "csv"})
    previous = {"turnout": {"validVotes": older_feed.valid_votes}, "sources": {"cecSourceInfo": older_feed.source_info}}
    assert not sources.older_than_published(bigger, previous)                                  # more counted than what is published: newer, though it carries no source time
    smaller = replace(bigger, valid_votes=older_feed.valid_votes - 10)
    assert sources.older_than_published(smaller, previous)                                     # an undated file with fewer votes still cannot replace a dated snapshot
