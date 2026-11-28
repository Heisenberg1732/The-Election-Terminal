"""Early-vote retention, per-source clocks, retries, history and open-map revisions (improvements.txt, U.S. early voting expansion, stages B and E). Fixtures and temp files only."""
from __future__ import annotations

import gzip
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from app.services import civicapi_early_vote as civic
from app.services import early_vote_collector as ec
from app.services import nbc_early_vote_client as nbc
from app.services.polling_state import PollingState
from ingestion import build_early_vote, build_early_vote_nbc

NOW = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)


def _national(snapshot="2026-10-27", states=None):
    states = states if states is not None else {"FL": {"Democratic": 5}, "GA": {"Unspecified": 9}}
    return lambda category: {"snapshot_date": snapshot, "states": states}


def _doc(total, snapshot="2026-10-27", counties=None):
    return {"snapshot_date": snapshot, "statewide": {"Democratic": total}, "regions": counties or {}}


PREVIOUS = {"snapshotDate": "2026-10-20", "states": {
    "FL": {"categories": {"returned": {"snapshotDate": "2026-10-20", "checkedAt": "old", "status": "ok", "statewide": {"Democratic": 7}, "counties": {"Alachua": {"Democratic": 7}}}}},
    "TX": {"categories": {"inperson": {"snapshotDate": "2026-10-20", "checkedAt": "old", "status": "ok", "statewide": {"Unspecified": 50}, "counties": {}}}},
}}


# ---- civicAPI builder ---------------------------------------------------------------------------------------------------------------------------------------------
def test_a_failed_state_fetch_keeps_the_last_good_numbers_with_their_original_date_and_reports_the_key():
    def state(code, category):
        if (code, category) == ("FL", "returned"):
            raise civic.EarlyVoteFetchError("down")
        return None

    data = build_early_vote.build(previous=PREVIOUS, national=_national(), state=state, now=NOW)
    block = data["states"]["FL"]["categories"]["returned"]
    assert block["statewide"] == {"Democratic": 7} and block["snapshotDate"] == "2026-10-20" and block["status"] == "kept_unavailable"
    assert "FL/returned" in data["report"]["failed"] and "FL/returned" in data["report"]["kept_unavailable"]


def test_an_empty_answer_is_not_withdrawal_and_a_confirmed_zero_is_stored_as_zero():
    def state(code, category):
        if (code, category) == ("FL", "requested"):
            return {"snapshot_date": "2026-10-27", "statewide": {"Democratic": 0}, "regions": {}}     # the source says zero
        return None                                                                                  # the source says nothing

    data = build_early_vote.build(previous=PREVIOUS, national=_national(states={}), state=state, now=NOW)
    assert data["states"]["FL"]["categories"]["requested"]["statewide"] == {"Democratic": 0}
    assert data["states"]["FL"]["categories"]["returned"]["status"] == "kept_not_returned"
    assert data["states"]["FL"]["categories"]["returned"]["statewide"] == {"Democratic": 7}


def test_a_partial_national_response_cannot_erase_states_and_a_national_failure_is_reported():
    def national(category):
        if category == "inperson":
            raise civic.EarlyVoteFetchError("national down")
        return {"snapshot_date": "2026-10-27", "states": {"GA": {"Unspecified": 9}}}               # FL and TX missing from the national document

    data = build_early_vote.build(previous=PREVIOUS, national=national, state=lambda c, k: None, now=NOW)
    assert {"FL", "TX", "GA"} <= set(data["states"])                                               # the union, not just today's list
    assert "national/inperson" in data["report"]["failed"]
    assert data["states"]["TX"]["categories"]["inperson"]["statewide"] == {"Unspecified": 50}


def test_a_state_never_seen_stays_absent_not_zero():
    data = build_early_vote.build(previous={}, national=_national(states={"GA": {"Unspecified": 9}}), state=lambda c, k: None, now=NOW)
    assert "ZZ" not in data["states"] and data["states"]["GA"]["categories"]["returned"]["statewide"] == {"Unspecified": 9}


def test_a_targeted_retry_refetches_only_the_failed_keys_and_skips_the_national_documents():
    asked = []

    def state(code, category):
        asked.append((code, category))
        return _doc(11)

    def national(category):
        raise AssertionError("a retry must not re-read the national documents")

    data = build_early_vote.build(previous=PREVIOUS, national=national, state=state, now=NOW, only=["FL/returned"])
    assert asked == [("FL", "returned")]
    assert data["states"]["FL"]["categories"]["returned"]["statewide"] == {"Democratic": 11} and data["states"]["TX"]["categories"]["inperson"]["statewide"] == {"Unspecified": 50}


def test_mixed_dates_keep_their_own_snapshot_dates():
    def state(code, category):
        return _doc(1, snapshot="2026-10-27" if category == "returned" else "2026-10-23")

    data = build_early_vote.build(previous={}, national=_national(states={"FL": {}}), state=state, now=NOW)
    cats = data["states"]["FL"]["categories"]
    assert cats["returned"]["snapshotDate"] == "2026-10-27" and cats["inperson"]["snapshotDate"] == "2026-10-23" and data["snapshotDate"] == "2026-10-27"


# ---- NBC builder --------------------------------------------------------------------------------------------------------------------------------------------------
def test_nbc_builder_retains_last_good_and_retries_only_what_failed():
    old = {"states": {"FL": {"cast": 9, "party_source": "state"}, "TX": {"cast": 4, "party_source": "targetSmart"}}}

    def fetch(name, etag=None):
        if name == "Florida":
            raise nbc.NbcEarlyVoteError("down")
        return None if name in ("Texas", "Alabama") else {"cast": 1}

    data = build_early_vote_nbc.build([("FL", "Florida"), ("TX", "Texas"), ("GA", "Georgia"), ("AL", "Alabama")], previous=old, fetch=fetch, now=NOW)
    assert data["states"]["FL"]["status"] == "kept_unavailable" and data["states"]["FL"]["cast"] == 9
    assert data["states"]["TX"]["status"] == "kept_not_returned" and data["states"]["TX"]["party_source"] == "targetSmart"        # the model label survives
    assert data["states"]["GA"]["cast"] == 1 and "AL" not in data["states"] and data["report"]["failed"] == ["FL"]
    asked = []
    build_early_vote_nbc.build([("FL", "Florida"), ("TX", "Texas")], previous=data, fetch=lambda n, etag=None: asked.append(n) or {"cast": 2}, now=NOW, only=["FL"])
    assert asked == ["Florida"]


# ---- collector ---------------------------------------------------------------------------------------------------------------------------------------------------
class Harness:
    def __init__(self, tmp_path, *, files=("a.json",)):
        self.static = tmp_path / "static"
        self.static.mkdir()
        self.now = NOW
        self.calls = []
        self.results: list = []                       # queue of dicts (a build) or exceptions
        self.payload = {"states": {"FL": {"returned": 1}}}
        self.source = ec.EarlyVoteSource("t", "Test", "x:y", files, "official")
        self.collector = ec.EarlyVoteCollector(state=PollingState(tmp_path / "s.json"), sources=(self.source,), static=self.static, history_dir=tmp_path / "hist",
                                               runner=self._run, coverage_path=tmp_path / "coverage.txt", lock_path=tmp_path / "lock", clock=lambda: self.now)

    def _run(self, path, only):
        self.calls.append(only)
        outcome = self.results.pop(0) if self.results else {"report": {"failed": []}}
        if isinstance(outcome, Exception):
            raise outcome
        (self.static / "a.json").write_text(json.dumps({**self.payload, "builtAt": str(self.now), "report": outcome.get("report")}), encoding="utf-8")
        return outcome

    def work(self, advance=timedelta(0)):
        self.now += advance
        return self.collector.work("t")


def test_seed_uses_file_age_so_a_restart_does_not_refetch_fresh_numbers(tmp_path):
    h = Harness(tmp_path)
    (h.static / "a.json").write_text("{}")
    mtime = (h.static / "a.json").stat().st_mtime
    os.utime(h.static / "a.json", (mtime, mtime))
    h.now = datetime.fromtimestamp(mtime, timezone.utc) + timedelta(hours=3)
    h.collector.seed()
    assert h.collector.due_sources(h.now) == []
    assert h.collector.due_sources(h.now + timedelta(hours=22)) == [h.source]                       # due a day after the file was written, not the day after the restart


def test_a_never_checked_source_is_due_and_success_reschedules_in_24_hours_without_repeating(tmp_path):
    h = Harness(tmp_path)
    assert h.collector.due_sources(h.now) == [h.source]
    assert h.work()["ok"] and h.calls == [None]
    assert h.collector.due_sources(h.now + timedelta(hours=23)) == []
    assert h.collector.due_sources(h.now + timedelta(hours=24)) == [h.source]


def test_dataset_revision_advances_only_on_real_change_not_on_a_recheck(tmp_path):
    h = Harness(tmp_path)
    h.work()
    assert h.collector.state.get("t")["dataset_revision"] == 1
    h.work(timedelta(hours=24))                                    # new builtAt, same numbers
    assert h.collector.state.get("t")["dataset_revision"] == 1 and h.collector.state.get("t")["last_changed_at"] == NOW.isoformat()
    h.payload = {"states": {"FL": {"returned": 2}}}
    h.work(timedelta(hours=24))
    assert h.collector.state.get("t")["dataset_revision"] == 2
    assert h.collector.revisions_public() == {"revision": 2, "sources": {"t": {"revision": 2, "changed_at": h.now.isoformat()}}}


def test_whole_run_failure_retries_after_30_then_120_minutes_then_waits_for_the_next_day(tmp_path):
    h = Harness(tmp_path)
    h.results = [RuntimeError("boom"), RuntimeError("boom"), RuntimeError("boom")]
    assert h.work()["ok"] is False
    assert h.collector.due_sources(h.now + timedelta(minutes=29)) == [] and h.collector.due_sources(h.now + timedelta(minutes=30)) == [h.source]
    h.work(timedelta(minutes=30))
    assert h.collector.due_sources(h.now + timedelta(minutes=119)) == [] and h.collector.due_sources(h.now + timedelta(minutes=120)) == [h.source]
    h.work(timedelta(minutes=120))
    assert h.collector.due_sources(h.now + timedelta(hours=23)) == [] and h.collector.due_sources(h.now + timedelta(hours=24)) == [h.source]   # two retries, then the daily check
    record = h.collector.state.get("t")
    assert record["failure_streak"] == 3 and record["parse_status"] == "failed"
    assert h.collector.snapshot()["unhealthy"] == ["t"]


def test_partial_failure_retries_only_the_failed_keys_then_recovers(tmp_path):
    h = Harness(tmp_path)
    h.results = [{"report": {"failed": ["FL/returned", "TX/inperson"]}}, {"report": {"failed": []}}]
    assert h.work()["partial"] is True
    assert h.collector.state.get("t")["pending_retry"] == ["FL/returned", "TX/inperson"] and h.collector.state.get("t")["parse_status"] == "partial"
    h.work(timedelta(minutes=30))
    assert h.calls == [None, ["FL/returned", "TX/inperson"]]                                         # the retry names only what failed
    record = h.collector.state.get("t")
    assert record["pending_retry"] == [] and record["failure_streak"] == 0 and record["parse_status"] == "ok" and record["last_success_at"] == h.now.isoformat()


def test_a_national_document_failure_reruns_the_whole_check(tmp_path):
    h = Harness(tmp_path)
    h.results = [{"report": {"failed": ["national/returned"]}}]
    h.work()
    h.work(timedelta(minutes=30))
    assert h.calls == [None, None]


def test_each_real_change_keeps_one_dated_history_file_and_old_ones_are_pruned(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, "HISTORY_DAYS", 2)
    h = Harness(tmp_path)
    for day in range(4):
        h.payload = {"states": {"FL": {"returned": day}}}
        h.work(timedelta(days=1))
    files = sorted((tmp_path / "hist" / "t").glob("*.json.gz"))
    assert len(files) == 2
    with gzip.open(files[-1], "rt", encoding="utf-8") as handle:
        saved = json.load(handle)
    assert saved["files"]["a.json"]["states"]["FL"]["returned"] == 3


def test_digest_ignores_check_times_and_statuses_only(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"builtAt": "x", "report": {"a": 1}, "states": {"FL": {"status": "ok", "checkedAt": "1", "n": 1}}}))
    first = ec.outputs_digest(("a.json",), tmp_path)
    (tmp_path / "a.json").write_text(json.dumps({"builtAt": "y", "report": {"a": 2}, "states": {"FL": {"status": "kept_unavailable", "checkedAt": "2", "n": 1}}}))
    assert ec.outputs_digest(("a.json",), tmp_path) == first
    (tmp_path / "a.json").write_text(json.dumps({"builtAt": "y", "states": {"FL": {"n": 2}}}))
    assert ec.outputs_digest(("a.json",), tmp_path) != first


def test_registry_entries_resolve_and_declare_an_authority():
    for source in ec.SOURCES:
        assert callable(ec._resolve(source.run)) and source.outputs and source.authority in {"official", "aggregator", "media"}


def test_revision_endpoint_and_ops_snapshot():
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    body = client.get("/api/early-vote/revision").json()
    assert "revision" in body and {"civicapi", "nbc"} <= set(body["sources"])
    assert "early_vote" in client.get("/api/ops/jobs").json()
    assert pytest is not None


def test_nbc_conditional_get_skips_unchanged_documents_and_sends_the_etag():
    old = {"states": {"TX": {"cast": 4, "etag": "abc", "party_source": "targetSmart"}}}
    seen = []

    def fetch(name, etag=None):
        seen.append(etag)
        return nbc.NOT_MODIFIED

    data = build_early_vote_nbc.build([("TX", "Texas")], previous=old, fetch=fetch, now=NOW)
    assert seen == ["abc"] and data["states"]["TX"]["cast"] == 4 and data["states"]["TX"]["status"] == "ok" and data["report"]["unchanged"] == ["TX"]


def test_nbc_client_sends_if_none_match_and_reads_a_304():
    class R:
        def __init__(self, status, headers=None, payload=None):
            self.status_code, self.headers, self._p = status, headers or {}, payload or {}

        def json(self):
            return self._p

    captured = {}

    def get(url, headers, timeout):
        captured.update(headers)
        return R(304)

    assert nbc.fetch_state("Texas", etag="abc", get=get, sleep=lambda s: None) is nbc.NOT_MODIFIED and captured["If-None-Match"] == "abc"
    body = {"earlyVoteData": {"votesCast": 5, "ballotRequests": 1}}
    facts = nbc.fetch_state("Texas", get=lambda url, headers, timeout: R(200, {"ETag": "xyz"}, body), sleep=lambda s: None)
    assert facts["etag"] == "xyz" and facts["cast"] == 5


def test_only_one_writer_runs_at_a_time_and_a_stale_lock_is_taken_over(tmp_path):
    lock = tmp_path / "lock"
    with ec.single_writer(lock) as first:
        assert first is True and lock.exists()
        with ec.single_writer(lock) as second:
            assert second is False                                  # a second run does nothing while the first holds it
    assert not lock.exists()
    lock.write_text("999 old")
    os.utime(lock, (0, 0))                                          # a crashed run's lock, long since stale
    with ec.single_writer(lock, stale_seconds=60) as taken:
        assert taken is True


def test_a_busy_lock_is_reported_not_counted_as_a_failure(tmp_path):
    h = Harness(tmp_path)
    with ec.single_writer(tmp_path / "lock"):
        outcome = h.collector.work("t")
    assert outcome == {"source": "t", "ok": False, "busy": True}
    assert h.collector.state.get("t")["failure_streak"] == 0 and h.calls == []
