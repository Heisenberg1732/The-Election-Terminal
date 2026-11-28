"""Tests for the 2026-general live-results consistency contract: provenance
fields on snapshots, the column backfill helper, state-coverage routing in
CompositeResultsProvider, and the ops metrics module."""
import asyncio
from datetime import datetime, timezone

from sqlalchemy import create_engine, inspect, text

from app.services import live_ops_metrics
from app.services.results_provider import (
    REPORTING_BASIS_UNKNOWN,
    CompositeResultsProvider,
    RaceResultRecord,
    ResultsProvider,
)

NOW = datetime(2026, 11, 3, 23, 0, tzinfo=timezone.utc)


def test_record_defaults_keep_old_positional_construction_working():
    rec = RaceResultRecord("A", None, 10, 0.5, 0.2, False, NOW)
    assert rec.reporting_basis == REPORTING_BASIS_UNKNOWN
    assert rec.source_published_at is None


class _Stub(ResultsProvider):
    def __init__(self, coverage, result):
        self.STATE_FIPS_COVERAGE = coverage
        self.result = result
        self.calls = 0

    async def fetch_results(self, race):
        self.calls += 1
        return self.result


class _Race:
    class office:
        state_fips = "12"


def test_composite_skips_providers_that_do_not_cover_the_state():
    wrong = _Stub(frozenset({"06"}), [RaceResultRecord("X", None, 1, 1.0, 1.0, False, NOW)])
    right = _Stub(None, [RaceResultRecord("Y", None, 2, 1.0, 1.0, False, NOW)])
    composite = CompositeResultsProvider([wrong, right])
    out = asyncio.run(composite.fetch_results(_Race()))
    assert wrong.calls == 0
    assert out[0].candidate_external_id == "Y"
    assert composite.covers_state("12") and composite.covers_state("06")


def test_composite_covers_nothing_when_every_provider_excludes_the_state():
    composite = CompositeResultsProvider([_Stub(frozenset({"06"}), None)])
    assert not composite.covers_state("12")


def test_ensure_columns_adds_missing_nullable_columns(tmp_path, monkeypatch):
    from app import db

    eng = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE result_snapshots (id INTEGER PRIMARY KEY)"))
    monkeypatch.setattr(db, "engine", eng)
    from app.models.election import ResultSnapshot

    table = ResultSnapshot.__table__
    assert table.name == "result_snapshots"
    db._ensure_columns()
    db._ensure_columns()  # idempotent
    cols = {c["name"] for c in inspect(eng).get_columns("result_snapshots")}
    assert {"reporting_basis", "source_published_at"} <= cols


def test_ops_metrics_track_errors_changes_and_regressions():
    live_ops_metrics.reset()
    live_ops_metrics.record_fetch("12", got_data=True)
    live_ops_metrics.record_fetch_error("12", "boom")
    live_ops_metrics.record_change("12")
    live_ops_metrics.record_unmatched_candidate("12", "Smith")
    live_ops_metrics.record_vote_regression("12", 1, "Jones", None, 100, 90)
    snap = live_ops_metrics.snapshot()["12"]
    assert snap["fetch_errors"] == 1 and snap["last_error"] == "boom"
    assert snap["last_data_at"] and snap["last_change_at"]
    assert snap["unmatched_candidates"] == {"Smith": 1}
    assert snap["vote_regressions"][0]["new_votes"] == 90
    live_ops_metrics.reset()


def test_live_state_distinguishes_awaiting_unavailable_and_live():
    from app.services.state_results_coverage import live_state

    covered = {"12"}
    assert live_state("UPCOMING", "12", covered, False) is None
    assert live_state("CALLED", "12", covered, True) is None
    assert live_state("LIVE", "12", covered, False) == "AWAITING"
    assert live_state("LIVE", "12", covered, True) == "LIVE"
    assert live_state("LIVE", "99", covered, False) == "UNAVAILABLE"


def test_final_check_due_follows_the_states_legal_certification_deadline():
    from datetime import date

    from app.services import certification_windows as cw

    cw.reload()
    # Arizona's state canvass deadline is Nov 23-24 (A.R.S. 16-648): due the day after it, not 30 days out.
    due = cw.final_check_due_at("AZ", date(2026, 11, 3))
    assert due is not None
    assert date(2026, 11, 20) <= due.date() <= date(2026, 12, 3)
    # Anything that isn't the Nov 3 general keeps the caller's flat default.
    assert cw.final_check_due_at("AZ", date(2026, 8, 4)) is None
    assert cw.final_check_due_at(None, date(2026, 11, 3)) is None
    assert cw.final_check_due_at("ZZ", date(2026, 11, 3)) is None
