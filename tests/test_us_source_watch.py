"""The U.S. source watcher's cadence and its one-cycle contract (readers stubbed: no network)."""
from datetime import datetime, timedelta, timezone

from app.services import us_source_watch as watch


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def test_cadence_tightens_then_stops_before_polls_open():
    assert watch.next_interval(utc(2026, 10, 27, 12)) == timedelta(hours=6)
    assert watch.next_interval(utc(2026, 11, 2, 12)) == timedelta(hours=1)
    assert watch.next_interval(utc(2026, 11, 3, 12)) == timedelta(hours=1)
    assert watch.next_interval(utc(2026, 11, 11, 12)) == timedelta(days=1)


def test_run_once_survives_a_failing_reader_and_reports_changes(monkeypatch, tmp_path):
    registry = {"jurisdictions": [{"abbr": "XX", "readiness": "DISCOVERY"}]}
    written = {}

    def good(reg):
        reg["jurisdictions"][0]["readiness"] = "GENERAL_ENDPOINT_VERIFIED"
        return ["XX: general verified"]

    def bad(reg):
        raise RuntimeError("down")

    monkeypatch.setattr(watch, "READERS", (("bad", bad), ("good", good)))
    monkeypatch.setattr(watch.registry_tools, "load_registry", lambda: registry)
    monkeypatch.setattr(watch.registry_tools, "write_registry", lambda reg: written.update(reg))
    monkeypatch.setattr(watch.registry_tools, "REPORT_PATH", tmp_path / "report.md")
    monkeypatch.setattr(watch.registry_tools, "render_report", lambda reg: "report")
    lines = watch.run_once()
    assert any("reader failed" in line for line in lines) and "good: XX: general verified" in lines
    assert written["jurisdictions"][0]["readiness"] == "GENERAL_ENDPOINT_VERIFIED"
    assert (tmp_path / "report.md").read_text() == "report"
