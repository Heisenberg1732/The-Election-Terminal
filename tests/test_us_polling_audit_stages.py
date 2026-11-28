"""US polling audit (US_POLLING_AUDIT.md), stages 1-4: six-hour cadence and restart catch-up, incremental collection with checkpoints, batched reads, neutral-answer vocabulary, a split rejection
ledger, possible-correction review, provenance, partial-failure publication and per-source staleness."""
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event

from app.models.election import Poll, PollSourceRecord
from app.services.polling_scheduler import US_DAILY_INTERVAL, US_DAILY_KEY, PollingScheduler
from app.services.polling_state import PollingState
from ingestion import collect_us_polls as collector
from tests.test_collect_us_polls import TODAY, api_poll, db, make_race  # noqa: F401  (db is a fixture)


def scheduler(tmp_path, now, sweep=None):
    return PollingScheduler(state=PollingState(tmp_path / "state.json"), sources=(), us_daily_sweep=sweep, clock=lambda: now)


# ---- stage 1: the six-hour schedule -------------------------------------------------------------------------------------------------------------------------------
def test_old_24_hour_deadline_is_pulled_in_and_a_stale_attempt_catches_up_at_once(tmp_path):
    now = datetime(2026, 10, 29, 20, 0, tzinfo=timezone.utc)
    s = scheduler(tmp_path, now)
    attempt = now - timedelta(hours=7)
    s.state.update(US_DAILY_KEY, last_attempt_at=attempt.isoformat(), next_due_at=(attempt + timedelta(days=1)).isoformat())
    s.seed()
    assert s.state.is_due(US_DAILY_KEY, now)                                     # last attempt already older than six hours: one immediate catch-up
    fresh = now - timedelta(hours=2)
    s.state.update(US_DAILY_KEY, last_attempt_at=fresh.isoformat(), next_due_at=(fresh + timedelta(days=1)).isoformat())
    s.seed()
    assert datetime.fromisoformat(s.state.get(US_DAILY_KEY)["next_due_at"]) == fresh + US_DAILY_INTERVAL


def test_interval_is_elapsed_utc_time_across_the_november_1_clock_change(tmp_path):
    start = datetime(2026, 11, 1, 4, 30, tzinfo=timezone.utc)                    # 12:30 a.m. EDT; the clocks fall back at 6:00 UTC
    s = scheduler(tmp_path, start, lambda: {"sources": {"x": {"status": "ok"}}, "inserted": 0, "errors": []})
    s.work(US_DAILY_KEY, "us_daily")
    assert datetime.fromisoformat(s.state.get(US_DAILY_KEY)["next_due_at"]) - start == timedelta(hours=6)


def test_a_partial_run_retries_in_six_hours_and_a_failed_source_shows_as_stale_on_its_own(tmp_path):
    now = datetime(2026, 10, 29, tzinfo=timezone.utc)
    health = {"pollresults:senate": {"status": "failed", "error": "503"}, "yougov": {"status": "ok"}}
    s = scheduler(tmp_path, now, lambda: {"sources": {"yougov": {"status": "ok"}}, "inserted": 0, "errors": [{"source": "senate"}], "sourceHealth": health})
    s.work(US_DAILY_KEY, "us_daily")
    lane = s.snapshot()["lanes"][US_DAILY_KEY]
    assert lane["parse_status"] == "partial"
    assert lane["sources"]["pollresults:senate"]["failure_streak"] == 1 and lane["sources"]["pollresults:senate"]["stale"] is True
    assert lane["sources"]["yougov"]["failure_streak"] == 0 and lane["sources"]["yougov"]["stale"] is False


def test_polls_committed_before_a_sweep_raised_are_still_announced(tmp_path):
    now = datetime(2026, 10, 29, tzinfo=timezone.utc)
    def sweep():
        error = RuntimeError("boom")
        error.partial_inserted = 3
        raise error
    s = scheduler(tmp_path, now, sweep)
    result = s.work(US_DAILY_KEY, "us_daily")
    assert not result["ok"] and result["changed"] and result["inserted"] == 3
    assert s.state.get(US_DAILY_KEY)["dataset_revision"] == 1


# ---- stage 2: incremental collection and batched reads -------------------------------------------------------------------------------------------------------
class Pages:
    def __init__(self, pages):
        self.pages, self.calls = pages, 0

    def __call__(self, url, params=None):
        index = int((params or {}).get("cursor") or 0)
        self.calls += 1
        last = index + 1 >= len(self.pages)
        return json.dumps({"results": self.pages[index], "cursor": None if last else str(index + 1)}).encode()


def rows(*ids):
    return [{"pollId": i, "n": i} for i in ids]


def test_incremental_read_stops_after_the_first_fully_known_page_and_still_sees_new_records():
    pages = [rows("n1", "n2"), rows("a", "b"), rows("c", "d"), rows("e", "f")]
    known = {r["pollId"]: collector.row_hash(r) for page in pages[1:] for r in page}
    web = collector.Web()
    web.get = Pages(pages)
    got = web.api("senate", known)
    assert [r["pollId"] for r in got] == ["n1", "n2", "a", "b"] and web.get.calls == 2
    full = collector.Web()
    full.get = Pages(pages)
    assert len(full.api("senate")) == 8 and full.get.calls == 4


def test_a_corrected_source_record_is_not_treated_as_known():
    pages = [rows("a", "b"), rows("c", "d")]
    known = {r["pollId"]: collector.row_hash(r) for page in pages for r in page}
    pages[0][0] = {"pollId": "a", "n": "corrected"}
    web = collector.Web()
    web.get = Pages(pages)
    assert len(web.api("senate", known)) == 4                                    # page 1 is not all known, so the walk continues to the next page


def test_routine_run_inserts_nothing_when_unchanged_and_checkpoints_after_commit(db, monkeypatch, tmp_path):
    race = make_race(db)
    db.commit()
    monkeypatch.setattr(collector, "REPORT", tmp_path / "report.json")
    monkeypatch.setattr(collector, "CHECKPOINTS", tmp_path / "checkpoints.json")
    monkeypatch.setattr(collector, "REVIEW", tmp_path / "none")
    monkeypatch.setattr(collector.time, "sleep", lambda _: None)
    feed = {"pollId": "p1", **api_poll()}

    class Web:
        def api(self, kind, known=None):
            return [feed] if kind == "senate" else []

    first = collector.main(sections=("api",), session_factory=lambda: db, web=Web(), full=None)
    assert first["fullPass"] is True and first["inserted"] == 1                  # no earlier full pass: promoted to a full one
    second = collector.main(sections=("api",), session_factory=lambda: db, web=Web(), full=None)
    assert second["fullPass"] is False and second["inserted"] == 0 and second["apiRecords"]["senate"]["new_or_changed"] == 0
    assert db.query(Poll).count() == 1 and race.id
    saved = json.loads((tmp_path / "checkpoints.json").read_text())
    assert "p1" in saved["api"]["senate"]["seen"] and saved["lastFullAt"]


def test_failed_source_does_not_advance_its_checkpoint(db, monkeypatch, tmp_path):
    make_race(db)
    db.commit()
    monkeypatch.setattr(collector, "REPORT", tmp_path / "report.json")
    monkeypatch.setattr(collector, "CHECKPOINTS", tmp_path / "checkpoints.json")

    class Web:
        def api(self, kind, known=None):
            if kind == "senate":
                raise ValueError("source down")
            return []

    report = collector.main(sections=("api",), session_factory=lambda: db, web=Web())
    assert any(e["source"] == "pollresults:senate" for e in report["errors"])
    assert report["sourceHealth"]["pollresults:senate"]["status"] == "failed"
    assert json.loads((tmp_path / "checkpoints.json").read_text())["api"]["senate"]["seen"] == {}


def test_import_reads_polls_in_batches_not_per_race(db):
    races = [make_race(db) for _ in range(12)]
    db.commit()
    questions = []
    for race in races:
        poll = api_poll()
        questions += list(collector.api_questions([poll], [race], {"42": "PA"}, TODAY, Counter()))
    selects = []
    event.listen(db.get_bind(), "before_cursor_execute", lambda conn, cur, stmt, *a: selects.append(stmt) if stmt.lstrip().upper().startswith("SELECT") else None)
    stats = collector.import_questions(db, questions, dry_run=True)
    assert stats["inserted"] == 12
    assert len(selects) <= 4                                                     # one batched poll query + its responses + provenance, not one per race and poll


# ---- stage 3: matching vocabulary, ledger, corrections, provenance -------------------------------------------------------------------------------------------
def test_neutral_compound_label_does_not_reject_a_matchup(db):
    race = make_race(db)
    poll = api_poll()
    poll["questions"][0]["answers"][2]["candidateName"] = "Don't know/Someone else"
    assert len(list(collector.api_questions([poll], [race], {"42": "PA"}, TODAY, Counter()))) == 1


@pytest.mark.parametrize("change,reason", [
    ("wrong_candidate", "candidate_roster_mismatch"), ("minor_party", "candidate_roster_mismatch"), ("unsupported_stage", "unsupported_stage"),
    ("unsupported_office", "unsupported_office"), ("other_state", "no_stored_race_for_office_state_date_stage"),
])
def test_rejections_are_split_by_reason_without_changing_the_legacy_bucket(db, change, reason):
    race = make_race(db)
    poll = api_poll()
    q = poll["questions"][0]
    if change == "wrong_candidate": q["answers"][0]["candidateName"] = "Nobody Known"
    if change == "minor_party": q["answers"].append({"candidateName": "Gregory Levy", "party": "LIB", "pct": 2})
    if change == "unsupported_stage": q["stage"] = "primary runoff"
    if change == "unsupported_office": poll["officeType"] = "Mayor"
    if change == "other_state": poll["state"] = "OH"
    rejected, detail = Counter(), Counter()
    assert list(collector.api_questions([poll], [race], {"42": "PA"}, TODAY, rejected, detail)) == []
    assert rejected["unmatched_race_or_candidate"] == 1 and detail[reason] == 1


def test_changed_numbers_for_the_same_survey_wait_in_review_and_change_nothing(db):
    race = make_race(db)
    first = list(collector.api_questions([api_poll()], [race], {"42": "PA"}, TODAY, Counter()))
    collector.import_questions(db, first)
    corrected = api_poll()
    corrected["questions"][0]["answers"][0]["pct"] = 51
    corrected["questions"][0]["answers"][1]["pct"] = 43
    stats = collector.import_questions(db, list(collector.api_questions([corrected], [race], {"42": "PA"}, TODAY, Counter())))
    assert stats["duplicate"] == 1 and stats["correction_review"] == 1 and "inserted" not in stats
    poll = db.query(Poll).one()
    assert sorted(round(r.pct, 2) for r in poll.responses) == [.45, .49]         # untouched: a correction needs evidence, not a silent overwrite
    from app.services import polling_review_queue
    assert polling_review_queue.load()[-1]["kind"] == "possible_correction"


def test_rounding_level_differences_are_not_corrections(db):
    race = make_race(db)
    collector.import_questions(db, list(collector.api_questions([api_poll()], [race], {"42": "PA"}, TODAY, Counter())))
    same = api_poll()
    same["questions"][0]["answers"][0]["pct"] = 49.4
    assert "correction_review" not in collector.import_questions(db, list(collector.api_questions([same], [race], {"42": "PA"}, TODAY, Counter())))


def test_provenance_is_recorded_once_and_a_revised_source_record_is_counted(db):
    race = make_race(db)
    poll = {**api_poll(), "pollId": "abc", "createdAt": "10/29/26 13:30"}
    poll["questions"][0]["questionId"] = "q1"
    collector.import_questions(db, list(collector.api_questions([poll], [race], {"42": "PA"}, TODAY, Counter())))
    collector.import_questions(db, list(collector.api_questions([poll], [race], {"42": "PA"}, TODAY, Counter())))
    row = db.query(PollSourceRecord).one()
    assert (row.source_id, row.context, row.source_posted, row.revisions) == ("abc", "senate:q1", "10/29/26 13:30", 0) and row.poll_id == db.query(Poll).one().id
    poll["questions"][0]["answers"][0]["pct"] = 50
    stats = collector.import_questions(db, list(collector.api_questions([poll], [race], {"42": "PA"}, TODAY, Counter())))
    assert stats["source_revised"] == 1 and db.query(PollSourceRecord).one().revisions == 1 and db.query(Poll).count() == 1


def test_same_poll_id_in_two_races_keeps_two_provenance_contexts(db):
    senate, governor = make_race(db), make_race(db)
    sen = {**api_poll(), "pollId": "shared"}
    sen["questions"][0]["questionId"] = "s"
    gov = {**api_poll(), "pollId": "shared"}
    gov["questions"][0]["questionId"] = "g"
    collector.import_questions(db, list(collector.api_questions([sen], [senate], {"42": "PA"}, TODAY, Counter())) + list(collector.api_questions([gov], [governor], {"42": "PA"}, TODAY, Counter())))
    assert db.query(PollSourceRecord).count() == 2 and db.query(Poll).count() == 2


# ---- stage 4: reporting ---------------------------------------------------------------------------------------------------------------------------------------
def test_upcoming_coverage_excludes_past_and_lists_unpolled_races(db):
    polled, unpolled = make_race(db), make_race(db)
    collector.import_questions(db, list(collector.api_questions([api_poll()], [polled], {"42": "PA"}, TODAY, Counter())))
    by_kind, missing = collector.upcoming_coverage(db, TODAY)
    assert by_kind["SENATE"] == {"contests": 2, "with_any_poll": 1, "with_recent_fieldwork": 1}
    assert [m["raceId"] for m in missing] == [unpolled.id]
    assert collector.upcoming_coverage(db, date(2026, 11, 4)) == ({}, [])
