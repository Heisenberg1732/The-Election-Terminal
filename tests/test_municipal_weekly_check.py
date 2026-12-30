"""Offline tests: no application database, scheduler changes or live requests."""
from datetime import datetime, timezone
import json
import sqlite3
import xml.etree.ElementTree as ET

import httpx
import pytest

from ingestion import municipal_weekly_check as weekly
from scripts.install_municipal_weekly_task import build_task_xml, NS


@pytest.fixture
def sample(tmp_path):
    config = {"year": 2026, "states": {"26": "MI"}, "database": "sample.db", "sources": [], "max_requests": 12}
    path = tmp_path / "data/municipal_geo/26.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"features": [{"properties": {"fips": g, "county_fips": "26001"}}
        for g in ("2600100001", "2600100002")]}))
    with sqlite3.connect(tmp_path / "sample.db") as db:
        db.executescript("""
        CREATE TABLE offices(id INTEGER,type TEXT,state_fips TEXT,district TEXT);
        CREATE TABLE races(id INTEGER,office_id INTEGER,election_type TEXT,party TEXT,election_date TEXT,is_runoff INTEGER);
        CREATE TABLE candidates(id INTEGER,race_id INTEGER,withdrawn INTEGER);
        CREATE TABLE municipal_snapshots(id INTEGER,race_id INTEGER,municipality_geoid TEXT,timestamp TEXT,
          source_name TEXT,candidate_id INTEGER,votes INTEGER,pct_reporting REAL,source_url TEXT);
        INSERT INTO offices VALUES(1,'GOVERNOR','26',NULL),(2,'HOUSE','26','1');
        INSERT INTO races VALUES(1,1,'GENERAL',NULL,'2026-11-03',0),(2,2,'GENERAL',NULL,'2026-11-03',0);
        INSERT INTO candidates VALUES(1,1,0),(2,1,0),(3,2,0),(4,2,0);
        """)
    return tmp_path, config


def add_batch(root, rid, geoid, candidates, timestamp="2026-11-17", source="Official County", reporting=1):
    with sqlite3.connect(root / "sample.db") as db:
        for candidate, votes in candidates:
            rowid = db.execute("SELECT COALESCE(MAX(id),0)+1 FROM municipal_snapshots").fetchone()[0]
            db.execute("INSERT INTO municipal_snapshots VALUES(?,?,?,?,?,?,?,?,?)",
                       (rowid, rid, geoid, timestamp, source, candidate, votes, reporting, "https://county.gov/results"))


def scope_for(result):
    house = next(r for r in result["races"] if r["id"] == 2)
    return {"races": {"2": {"race_signature": house["race_signature"],
        "municipality_geoids": ["2600100001"], "reviewed_at": "2026-11-18",
        "evidence_urls": ["https://county.gov/official-district-crosswalk"]}}}


def test_any_race_in_each_town_is_not_complete(sample):
    root, config = sample
    for geoid in ("2600100001", "2600100002"):
        add_batch(root, 1, geoid, [(1, 5), (2, 8)])
    result = weekly.coverage(root, config, {})
    assert result["states"]["26"]["with_any_results"]["GENERAL"] == 2
    assert not result["complete"]
    assert result["races"][1]["status"] == "district_applicability_needs_verification"


def test_stops_only_after_scoped_full_candidate_coverage(sample):
    root, config = sample
    for geoid in ("2600100001", "2600100002"):
        add_batch(root, 1, geoid, [(1, 5), (2, 0)])
    add_batch(root, 2, "2600100001", [(3, 9), (4, 4)])
    before = weekly.coverage(root, config, {})
    result = weekly.coverage(root, config, scope_for(before))
    assert result["complete"] and not result["pending_counties"]


@pytest.mark.parametrize("votes,reporting", [(None, 1), (4, .5), (-1, 1)])
def test_unknown_negative_and_partial_votes_are_not_complete(sample, votes, reporting):
    root, config = sample
    add_batch(root, 1, "2600100001", [(1, votes), (2, 3)], reporting=reporting)
    assert weekly.coverage(root, config, {})["races"][0]["missing_municipalities"] == 2


def test_latest_incomplete_batch_does_not_mix_with_old_complete_batch(sample):
    root, config = sample
    add_batch(root, 1, "2600100001", [(1, 1), (2, 2)])
    add_batch(root, 1, "2600100001", [(1, 10)], timestamp="2026-11-18", source="New Source")
    result = weekly.coverage(root, config, {})
    assert result["races"][0]["missing_municipalities"] == 2


def test_no_database_writes(sample):
    root, config = sample
    original = (root / "sample.db").read_bytes()
    weekly.coverage(root, config, {})
    assert (root / "sample.db").read_bytes() == original


def test_stale_scope_signature_is_rejected(sample):
    root, config = sample
    review = scope_for(weekly.coverage(root, config, {}))
    with sqlite3.connect(root / "sample.db") as db:
        db.execute("INSERT INTO candidates VALUES(5,2,0)")
    assert weekly.coverage(root, config, review)["races"][1]["missing_scope"]


def test_every_two_days_three_am_and_dst_slots():
    slot = weekly.check_slot
    assert slot(datetime(2026, 12, 16, 8, 0, tzinfo=timezone.utc)) == "2026-12-16T03:00:00-05:00"
    assert slot(datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)) == "2026-12-16T03:00:00-05:00"
    assert slot(datetime(2026, 12, 18, 7, 59, tzinfo=timezone.utc)) == "2026-12-16T03:00:00-05:00"
    assert slot(datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)) == "2026-12-18T03:00:00-05:00"
    assert slot(datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)) == "2026-12-14T03:00:00-05:00"
    assert slot(datetime(2026, 7, 9, 7, 0, tzinfo=timezone.utc)) == "2026-07-09T03:00:00-04:00"  # DST: 03:00 is 07:00 UTC
    assert slot(datetime(2026, 7, 9, 6, 59, tzinfo=timezone.utc)) == "2026-07-07T03:00:00-04:00"


def test_priority_sources_are_asked_before_the_long_tail():
    config = {"year": 2026, "max_requests": 1, "sources": [{"url": "https://state.gov/results"}]}
    seeds = [{"url": "https://county.gov/old"}, {"url": "https://state.gov/results"}]
    previous = {"sources": {"https://county.gov/old": {"checked_at": "2000-01-01"}}}
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="results"))) as client:
        run = weekly.research(config, seeds, previous, client=client)
    assert run["attempts"][0]["url"] == "https://state.gov/results"


def test_new_document_and_changed_page_are_reported():
    page = {"html": '<a href="/Results-2026.pdf">2026 election results</a>'}
    def respond(request):
        return httpx.Response(200, text=page["html"], headers={"content-type": "text/html"})
    seeds = [{"url": "https://county.gov/election"}]
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        first = weekly.research({"year": 2026, "max_requests": 1}, seeds, {}, client=client)
        page["html"] += "<p>updated</p>"
        second = weekly.research({"year": 2026, "max_requests": 2}, seeds, first, client=client)
    assert [d["url"] for d in first["new_documents"]] == ["https://county.gov/Results-2026.pdf"]
    assert not first["attempts"][0]["changed"]
    page_attempt = next(a for a in second["attempts"] if a["url"] == "https://county.gov/election")
    assert page_attempt["changed"] and second["new_documents"] == []


def test_conditional_get_reuses_links():
    def respond(request):
        assert request.headers["if-none-match"] == '"previous"'
        return httpx.Response(304)
    previous = {"etag": '"previous"', "sha256": "abc", "links": [{"url": "https://county.gov/results.pdf"}]}
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        out = weekly.check_source(client, {"url": "https://county.gov/results"}, previous, 2026)
    assert out["status"] == "unchanged" and out["links"] == previous["links"]


def test_failed_source_preserves_last_good_digest():
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403))) as client:
        out = weekly.research({"year": 2026}, [{"url": "https://county.gov/results"}],
            {"sources": {"https://county.gov/results": {"sha256": "old"}}}, client=client)
    assert out["sources"]["https://county.gov/results"]["sha256"] == "old"
    assert out["attempts"][0]["status"] == "failed"


def test_version_marker_discovers_public_detailed_feeds():
    url = "https://results.enr.clarityelections.com/MI/Example/123/current_ver.txt"
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="987"))) as client:
        out = weekly.check_source(client, {"url": url, "kind": "version"}, {}, 2026)
    assert any(link["url"].endswith("/987/json/details.json") for link in out["links"])


def test_old_year_documents_are_not_queued():
    links = weekly.discover_links('<a href="/2024/results.pdf">2024 precinct results</a>'
        '<a href="/2026/results.pdf">2026 precinct results</a>', "https://county.gov/", 2026)
    assert len(links) == 1 and "/2026/" in links[0]["url"]


def test_cross_authority_redirects_are_not_followed():
    def respond(request):
        assert request.url.host == "county.gov"
        return httpx.Response(302, headers={"Location": "https://127.0.0.1/private"})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ValueError, match="redirect"):
            weekly.check_source(client, {"url": "https://county.gov/results"}, {}, 2026)


def test_request_budget_and_deferred_work():
    seeds = [{"url": "https://county.gov/election1"}, {"url": "https://county.gov/election2"}]
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="results"))) as client:
        first = weekly.research({"year": 2026, "max_requests": 1}, seeds, {}, client=client)
        second = weekly.research({"year": 2026, "max_requests": 1}, seeds, first, client=client)
    assert first["deferred_requests"] == 1
    assert first["attempts"][0]["url"] != second["attempts"][0]["url"]


def test_lock_prevents_overlapping_runs(tmp_path):
    with weekly.exclusive_lock(tmp_path / "weekly.lock") as first:
        with weekly.exclusive_lock(tmp_path / "weekly.lock") as second:
            assert first and not second


def test_task_has_every_two_days_trigger_and_runs_python_directly(tmp_path):
    task = ET.fromstring(build_task_xml(tmp_path, "S-1-5-21-1234", datetime(2026, 12, 17, 12, tzinfo=timezone.utc)))
    ns = {"t": NS}
    assert task.findtext("t:Triggers/t:CalendarTrigger/t:StartBoundary", namespaces=ns) == "2026-12-18T03:00:00"
    assert task.findtext("t:Triggers/t:CalendarTrigger/t:ScheduleByDay/t:DaysInterval", namespaces=ns) == "2"
    assert task.findtext("t:Principals/t:Principal/t:RunLevel", namespaces=ns) == "LeastPrivilege"
    assert task.findtext("t:Settings/t:MultipleInstancesPolicy", namespaces=ns) == "IgnoreNew"
    assert task.findtext("t:Settings/t:WakeToRun", namespaces=ns) == "true"
    assert "pythonw.exe" in task.findtext("t:Actions/t:Exec/t:Command", namespaces=ns)
    assert "--scheduled" in task.findtext("t:Actions/t:Exec/t:Arguments", namespaces=ns)
    assert "--disable-task-on-complete" not in task.findtext("t:Actions/t:Exec/t:Arguments", namespaces=ns)


def test_government_lead_does_not_replace_verified_county_source(tmp_path):
    path = tmp_path / "output/research/municipal_county_search_2026-11-17/web_index.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([{"batch": [{"fips": "26001"}], "links": [
        {"url": "https://county.gov/election-results", "title": "Election results"}]}]))
    config = {"year": 2026, "sources": [{"county_fips": "26001", "url": "https://county.gov/election-results"}]}
    seeds = weekly.source_seeds(tmp_path, config, {"26001"})
    assert len(seeds) == 1 and seeds[0]["county_fips"] == "26001"
