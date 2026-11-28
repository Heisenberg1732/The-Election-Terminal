from datetime import datetime, timezone
import json

import httpx
import pytest

from app.services import upcoming_election_watch as watch


def good(url, previous):
    text = json.dumps({"Dates": {"Date": [{"ElectionDate": "11/03/2026"}]}}) if "ElectionDates" in url else '<a href="/results/2023">Historical results</a>'
    return dict(url=url, text=text, hash="one", etag="one", lastModified=None)


def test_public_monitor_is_explicitly_not_a_live_ingester(tmp_path):
    path = tmp_path / "sources.json"
    result = watch.run_once(fetcher=good, path=path)
    assert path.exists() and result["publicOnly"] and not result["resultsIngestedByMonitor"]
    assert set(result["events"]) == {"victoria", "spain", "southsudan", "louisiana"}
    assert not any(x["liveReadyVerified"] for x in result["events"].values())
    assert result["events"]["louisiana"]["status"] == "awaiting_date_scoped_publication"
    assert result["events"]["southsudan"]["pollCloseLocal"] is None
    assert not result["events"]["victoria"]["sources"][watch.SOURCES["victoria"]["urls"][0]]["links"]


def test_failed_or_blocked_sources_retain_last_good_evidence_as_stale(tmp_path):
    path = tmp_path / "sources.json"
    before = watch.run_once(fetcher=good, path=path)

    def blocked(url, old):
        raise httpx.HTTPStatusError("503 unavailable", request=httpx.Request("GET", url), response=httpx.Response(503))

    after = watch.run_once(fetcher=blocked, path=path)
    for event, block in after["events"].items():
        assert block["status"] == "public_sources_unreachable"
        for url, row in block["sources"].items():
            assert not row["reachable"] and row["error"]
            assert row["links"] == before["events"][event]["sources"][url]["links"]
            assert row["lastSuccessAt"] == before["events"][event]["sources"][url]["lastSuccessAt"]


def test_conditional_304_reuses_evidence_but_cannot_create_a_false_success(tmp_path):
    path = tmp_path / "sources.json"
    initial = watch.run_once(fetcher=lambda u, p: {"notModified": True}, path=path)
    assert all(not r["reachable"] for e in initial["events"].values() for r in e["sources"].values())
    watch.run_once(fetcher=good, path=path)
    result = watch.run_once(fetcher=lambda u, p: {"notModified": True}, path=path)
    assert all(r["reachable"] for e in result["events"].values() for r in e["sources"].values())


def test_only_reviewed_public_hosts_and_exact_victoria_election_links():
    html = """<a href="https://www.vec.vic.gov.au/results/state-election-results/2026-state-election-results">2026</a>
        <a href="https://evil.example/results/2026">2026</a>
        <a href="https://127.0.0.1/results/2026">2026</a>
        <a href="https://person:secret@nec.gov.ss/results/2026">2026</a>
        <a href="/results/state-election-results/2022-state-election-results">2022</a>"""
    links = watch.inspect_links(watch.SOURCES["victoria"]["urls"][0], html, "victoria")
    assert len(links) == 1 and not links[0]["dateVerified"]
    assert not watch.allowed("http://nec.gov.ss/")
    assert not watch.allowed("https://nec.gov.ss:8443/")


def test_cadence_near_polling_and_during_post_election_count():
    assert watch.interval(datetime(2026, 11, 9, tzinfo=timezone.utc)).total_seconds() == 3600
    assert watch.interval(datetime(2026, 11, 28, tzinfo=timezone.utc)).total_seconds() == 300
    assert watch.interval(datetime(2026, 12, 23, tzinfo=timezone.utc)).total_seconds() == 300


def test_verified_louisiana_close_is_nine_pm_eastern_and_south_sudan_stays_unknown():
    from app.services.election_calendar_service import _apply_polling_verification

    events = [{"country": "United States", "date": "2026-12-12", "closes": []}, {"country": "South Sudan", "date": "2026-12-22", "closes": []}]
    result = _apply_polling_verification(events, [])
    la = next(x for x in result if x["country"] == "United States")
    assert la["verifiedOn"] == "2026-11-09" and la["closes"][0]["basis"] == "confirmed"
    assert la["closes"][0]["utc"] == "2026-12-13T02:00:00Z"
    assert next(x for x in result if x["country"] == "South Sudan")["closes"] == []


@pytest.mark.asyncio
async def test_loop_registers_a_real_health_heartbeat(tmp_path, monkeypatch):
    import asyncio
    from app.services.job_registry import JobRegistry
    from app.services import job_registry

    registry = JobRegistry()
    monkeypatch.setattr(job_registry, "jobs", registry)
    monkeypatch.setattr(watch, "run_once", lambda: {"checked": True})
    registry.spawn_loop("upcoming_election_sources", watch.run_forever)
    try:
        for _ in range(30):
            if registry.jobs["upcoming_election_sources"].beating:
                break
            await asyncio.sleep(0.01)
        assert registry.jobs["upcoming_election_sources"].beating
        assert registry.snapshot()["jobs"]["upcoming_election_sources"]["last_error"] is None
    finally:
        await registry.shutdown()
