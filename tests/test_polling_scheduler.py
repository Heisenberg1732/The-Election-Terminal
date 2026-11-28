"""The worldwide polling collector: revision checks, persistent state, the source-aware scheduler and its public documents (fixtures only, no network)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

from app.services import wikipedia_revisions as wiki
from app.services.polling_scheduler import US_KEY, US_DAILY_KEY, PollingScheduler, latest_field_date, outputs_digest
from app.services.polling_state import PollingState
from ingestion import polling_sources as registry

NOW = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)


# ---- wikipedia_revisions -----------------------------------------------------------------------------------------------------------------------------------------
class FakeResponse:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._payload, self.headers = status, payload or {}, headers or {}

    def json(self):
        return self._payload


def _page(title, revid, pageid=1):
    return {"title": title, "pageid": pageid, "revisions": [{"revid": revid, "timestamp": "2026-10-26T00:00:00Z"}]}


@pytest.fixture(autouse=True)
def _no_spacing(monkeypatch):
    monkeypatch.setattr(wiki, "MIN_SPACING_SECONDS", 0.0)


def test_check_revisions_batches_fifty_and_follows_redirects():
    calls = []

    def get(url, params, headers, timeout):
        calls.append(params["titles"].split("|"))
        titles = params["titles"].split("|")
        redirects = [{"from": "Old", "to": "New"}] if "Old" in titles else []
        pages = [_page("New" if t == "Old" else t, 7) for t in titles]
        pages = list({p["title"]: p for p in pages}.values())
        return FakeResponse(payload={"query": {"redirects": redirects, "pages": pages}})

    titles = [f"Page {i}" for i in range(60)] + ["Old"]
    found = wiki.check_revisions(titles, get=get, sleep=lambda s: None)
    assert [len(c) for c in calls] == [50, 11]
    assert found["Old"].revid == 7 and found["Page 3"].revid == 7


def test_missing_page_is_reported_missing_not_unchanged():
    def get(url, params, headers, timeout):
        return FakeResponse(payload={"query": {"pages": [{"title": "Gone", "missing": True}]}})

    assert wiki.check_revisions(["Gone"], get=get, sleep=lambda s: None)["Gone"].missing


def test_retry_after_seconds_and_http_date():
    assert wiki.retry_after_seconds("12") == 12.0
    assert wiki.retry_after_seconds(None) is None
    assert wiki.retry_after_seconds("garbage") is None
    assert wiki.retry_after_seconds("Mon, 26 Oct 2026 12:00:30 GMT", now=NOW) == 30.0


def test_429_honours_retry_after_then_succeeds():
    sleeps, answers = [], iter([FakeResponse(429, headers={"Retry-After": "3"}), FakeResponse(payload={"query": {"pages": [_page("A", 1)]}})])

    def get(url, params, headers, timeout):
        return next(answers)

    assert wiki.check_revisions(["A"], get=get, sleep=sleeps.append)["A"].revid == 1
    assert any(3.0 <= s <= 3.6 for s in sleeps)


def test_maxlag_is_retried_and_exhaustion_is_a_failed_check():
    def get(url, params, headers, timeout):
        assert params["maxlag"] == wiki.MAXLAG
        return FakeResponse(payload={"error": {"code": "maxlag"}})

    with pytest.raises(wiki.RevisionCheckError):
        wiki.check_revisions(["A"], get=get, sleep=lambda s: None)


def test_timeout_and_hard_http_error_fail_the_check():
    def timeout(url, params, headers, timeout):
        raise requests.Timeout("slow")

    with pytest.raises(wiki.RevisionCheckError):
        wiki.check_revisions(["A"], get=timeout, sleep=lambda s: None)
    with pytest.raises(wiki.RevisionCheckError):
        wiki.check_revisions(["A"], get=lambda *a, **k: FakeResponse(403), sleep=lambda s: None)


# ---- polling_state ------------------------------------------------------------------------------------------------------------------------------------------------
def test_state_persists_and_is_due(tmp_path):
    path = tmp_path / "state.json"
    state = PollingState(path)
    assert state.is_due("x", NOW)
    state.update("x", next_due_at=(NOW + timedelta(minutes=5)).isoformat(), dataset_revision=2)
    assert not state.is_due("x", NOW) and state.is_due("x", NOW + timedelta(minutes=6))
    assert PollingState(path).get("x")["dataset_revision"] == 2
    state.get("x")["accepted_revisions"]["leak"] = 1                      # a returned copy never writes through
    assert PollingState(path).get("x")["accepted_revisions"] == {}


# ---- scheduler ----------------------------------------------------------------------------------------------------------------------------------------------------
class Harness:
    def __init__(self, tmp_path, revids=None):
        self.static = tmp_path / "data"
        self.static.mkdir()
        self.revids = revids or {"Page": 100}
        self.now = NOW
        self.builds = 0
        self.payload = {"polls": [{"fieldDate": "2026-10-20", "x": 1}], "builtAt": "t0"}
        self.fail_check = False
        self.fail_build = False
        self.source = registry.PollingSource("t", "TST", "Test", "scope", "x:y", lambda: ("Page",), ("t.json",), ("/api/t/",), ())
        self.scheduler = PollingScheduler(state=PollingState(tmp_path / "s.json"), sources=(self.source,), revisions=self._revisions, run=self._run,
                                          us_sweep=self._us, static_data=self.static, clock=lambda: self.now)
        self.us_calls = []

    def _revisions(self, titles):
        if self.fail_check:
            raise wiki.RevisionCheckError("down")
        return {t: wiki.Revision(t, 1, self.revids[t], "ts") for t in titles}

    def _run(self, path):
        if self.fail_build:
            raise ValueError("table changed shape")
        self.builds += 1
        (self.static / "t.json").write_text(json.dumps({**self.payload, "builtAt": f"t{self.builds}"}), encoding="utf-8")

    def _us(self, state, office, dry_run, race_ids=None):
        self.us_calls.append(race_ids)
        return {"inserted": 1 if race_ids is None or race_ids else 0, "pages": {"Page": {"races": [1, 2], "revid": self.revids["Page"]}}}

    def work(self, advance=timedelta(minutes=20)):
        self.now += advance
        return self.scheduler.work("t", "poll")


def test_first_check_builds_then_unchanged_check_does_not_rebuild(tmp_path):
    h = Harness(tmp_path)
    assert h.work()["changed"] is True and h.builds == 1
    result = h.work()
    assert result["ok"] and result["ran"] is False and h.builds == 1
    assert h.scheduler.state.get("t")["dataset_revision"] == 1


def test_moved_revision_builds_once_and_digest_ignores_build_time(tmp_path):
    h = Harness(tmp_path)
    h.work()
    h.revids["Page"] = 101
    result = h.work()
    assert result["ran"] and h.builds == 2
    assert result["changed"] is False                                      # only builtAt differed: no new dataset revision
    h.revids["Page"] = 102
    h.payload["polls"].append({"fieldDate": "2026-10-25", "x": 2})
    assert h.work()["changed"] is True
    assert h.scheduler.state.get("t")["dataset_revision"] == 2
    assert h.scheduler.state.get("t")["latest_field_date"] == "2026-10-25"


def test_failed_check_keeps_last_good_and_backs_off(tmp_path):
    h = Harness(tmp_path)
    h.work()
    good = (h.static / "t.json").read_text(encoding="utf-8")
    h.fail_check = True
    result = h.work()
    record = h.scheduler.state.get("t")
    assert result["ok"] is False and record["failure_streak"] == 1 and record["last_success_at"] is not None
    assert (h.static / "t.json").read_text(encoding="utf-8") == good
    assert h.scheduler.state.is_due("t", h.now) is False                   # backed off
    h.fail_check = False
    assert h.work(timedelta(hours=1))["ok"] and h.scheduler.state.get("t")["failure_streak"] == 0


def test_failed_parse_stays_retryable_and_is_not_accepted(tmp_path):
    h = Harness(tmp_path)
    h.work()
    h.revids["Page"] = 200
    h.fail_build = True
    assert h.work()["ok"] is False
    record = h.scheduler.state.get("t")
    assert record["fetched_revisions"]["Page"] == 200 and record["accepted_revisions"]["Page"] == 100 and record["parse_status"] == "failed"
    h.fail_build = False
    result = h.work(timedelta(hours=2))
    assert result["ran"] and h.scheduler.state.get("t")["accepted_revisions"]["Page"] == 200


def test_daily_reconcile_rebuilds_without_a_moved_revision(tmp_path):
    h = Harness(tmp_path)
    h.work()
    assert h.work(timedelta(hours=25))["ran"] is True and h.builds == 2


def test_seed_staggers_lanes_and_roster_is_its_own_lane(tmp_path):
    h = Harness(tmp_path)
    roster_source = registry.PollingSource("r", "RST", "R", "s", "x:y", lambda: ("P",), ("r.json",), ("/api/r/",), (), roster=("x:z",))
    sched = PollingScheduler(state=PollingState(tmp_path / "s2.json"), sources=(h.source, roster_source), clock=lambda: NOW)
    assert [k for k, _ in sched.lanes()] == ["t", "r", "r:roster", US_KEY, US_DAILY_KEY]
    sched.seed()
    dues = [sched.state.get(k)["next_due_at"] for k, _ in sched.lanes()]
    assert len(set(dues)) == len(dues) and dues == sorted(dues)


def test_us_lane_rereads_only_moved_pages(tmp_path):
    h = Harness(tmp_path)
    first = h.scheduler.work(US_KEY, "us")
    assert first["ran"] and h.us_calls == [None]                          # first run is the full sweep
    h.now += timedelta(minutes=40)
    assert h.scheduler.work(US_KEY, "us")["ran"] is False                 # nothing moved: no sweep
    h.revids["Page"] = 101
    h.now += timedelta(minutes=40)
    assert h.scheduler.work(US_KEY, "us")["ran"] and h.us_calls[-1] == [1, 2]


def test_public_revision_document_and_snapshot(tmp_path):
    h = Harness(tmp_path)
    h.work()
    doc = h.scheduler.revisions_public()
    assert doc["sources"]["t"]["revision"] == 1 and doc["sources"]["t"]["api_prefixes"] == ["/api/t/"]
    snap = h.scheduler.snapshot()
    assert snap["lanes"]["t"]["builds"] == 1 and snap["unhealthy_lanes"] == [] and snap["unsupported_us_categories"]
    for _ in range(3):
        h.fail_check = True
        h.now += timedelta(hours=7)
        h.scheduler.state.update("t", last_build_at=h.now.isoformat())
        h.scheduler.work("t", "poll")
    assert h.scheduler.snapshot()["unhealthy_lanes"] == ["t"]


def test_outputs_digest_ignores_volatile_keys_only(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"v": 1, "builtAt": "x"}), encoding="utf-8")
    first = outputs_digest(("a.json",), tmp_path)
    (tmp_path / "a.json").write_text(json.dumps({"v": 1, "builtAt": "y"}), encoding="utf-8")
    assert outputs_digest(("a.json",), tmp_path) == first
    (tmp_path / "a.json").write_text(json.dumps({"v": 2, "builtAt": "y"}), encoding="utf-8")
    assert outputs_digest(("a.json",), tmp_path) != first
    assert latest_field_date(("missing.json",), tmp_path) is None


# ---- registry and endpoints ---------------------------------------------------------------------------------------------------------------------------------------
def test_every_registered_source_resolves():
    for source in registry.SOURCES:
        assert source.wiki_pages() and all(isinstance(t, str) and t for t in source.wiki_pages())
        assert callable(registry.resolve(source.run))
        for path in source.roster:
            assert callable(registry.resolve(path))
        assert source.outputs and source.api_prefixes
    assert len({s.key for s in registry.SOURCES}) == len(registry.SOURCES)


def test_source_phase_follows_its_election():
    israel = registry.BY_KEY["israel"]
    assert israel.interval(NOW.date()) == registry.ACTIVE_INTERVAL
    assert israel.interval(datetime(2026, 12, 25).date()) == registry.DONE_INTERVAL
    assert registry.BY_KEY["italy"].interval(NOW.date()) == registry.QUIET_INTERVAL


def test_revision_and_ops_endpoints():
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    response = client.get("/api/polls/revision")
    assert response.status_code == 200 and "no-cache" in response.headers.get("cache-control", "").lower() or "no-store" in response.headers.get("cache-control", "").lower()
    body = response.json()
    assert "revision" in body and "brazil" in body["sources"] and US_KEY in body["sources"]
    assert "polling" in client.get("/api/ops/jobs").json()
