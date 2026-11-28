import asyncio
from datetime import datetime
import json
from zoneinfo import ZoneInfo

import pytest

from app.services import michigan_municipal_updater as updater


def test_refresh_is_frequent_at_counting_time_and_backs_off_after_canvass():
    tz = ZoneInfo("America/Detroit")
    assert updater.interval_seconds(datetime(2026, 11, 3, 20, 1, tzinfo=tz)) == 60
    assert updater.interval_seconds(datetime(2026, 11, 9, 20, tzinfo=tz)) == 3600
    assert updater.interval_seconds(datetime(2027, 1, 1, tzinfo=tz)) == 86400


def test_worker_notifies_only_municipal_changes_and_handles_registry_heartbeat(tmp_path, monkeypatch):
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"races": [1887], "sources": [], "checkedAt": "before"}))
    monkeypatch.setattr(updater, "REPORT", report)
    calls, beats = [], []

    class Process:
        returncode = 0

        async def communicate(self):
            report.write_text(json.dumps({"races": [1887], "sources": [], "checkedAt": "after"}))
            return b"loaded", b""

    async def spawn(*args, **kwargs):
        assert "ingestion.michigan_municipal" in args
        assert kwargs["stdout"] == asyncio.subprocess.PIPE
        return Process()

    async def broadcast(message):
        calls.append(message)

    async def once(broadcast):
        return {"sources": []}

    async def sleep(seconds):
        if seconds != 20:
            raise asyncio.CancelledError()

    monkeypatch.setattr(updater.asyncio, "create_subprocess_exec", spawn)
    asyncio.run(updater.run_once(broadcast))
    assert calls == [{"type": "municipal_results_update", "state_fips": "26", "race_ids": [1887]}]
    monkeypatch.setattr(updater, "run_once", once)
    monkeypatch.setattr(updater.asyncio, "sleep", sleep)
    monkeypatch.setattr(updater.jobs, "beat", lambda name, **kwargs: beats.append((name, kwargs)))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(updater.run_forever(broadcast))
    assert beats[0][0] == "michigan_municipal"
    assert beats[0][1]["next_in_seconds"] > 0
