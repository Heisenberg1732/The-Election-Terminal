"""When automatic publishing acts (scripts/auto_publish.py): only on changed program files, after they settle, never while an assistant is working."""
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import auto_publish as auto  # noqa: E402

QUIET = auto.QUIET_SECONDS


def step(now, current, state, busy=(), paused=False):
    return auto.decide(now, current, state, list(busy), paused)


def test_it_publishes_only_after_the_changes_have_settled():
    action, state = step(1000, "new", {"published": "old"})
    assert action == "waiting for the changes to settle"
    action, state = step(1000 + QUIET - 1, "new", state)
    assert action != "publish"
    assert step(1000 + QUIET, "new", state)[0] == "publish"


def test_another_change_starts_the_quiet_period_again():
    _, state = step(1000, "new", {"published": "old"})
    action, state = step(1000 + QUIET, "newer", state)
    assert action != "publish"
    assert step(1000 + 2 * QUIET, "newer", state)[0] == "publish"


def test_nothing_happens_when_nothing_changed_or_while_paused():
    assert step(10**6, "same", {"published": "same", "seen": "same", "since": 0})[0] == "up to date"
    assert step(10**6, "new", {"published": "old", "seen": "new", "since": 0}, paused=True)[0] == "paused"


def test_a_working_assistant_blocks_and_the_quiet_period_starts_after_it():
    _, state = step(1000, "new", {"published": "old"})
    action, state = step(5000, "new", state, busy=["assistant"])
    assert action.startswith("an assistant is working")
    assert step(5000 + QUIET - 1, "new", state)[0] != "publish"
    assert step(5000 + QUIET, "new", state)[0] == "publish"


def test_a_failed_publish_is_retried_later_and_then_waits_for_a_change():
    state = {"published": "old", "seen": "new", "since": 0, "failed": "new", "failed_at": 10_000, "attempts": 1}
    assert step(10_000 + 60, "new", state)[0] == "failed; will try again later"
    assert step(10_000 + auto.RETRY_SECONDS, "new", state)[0] == "publish"
    assert step(10**7, "new", {**state, "attempts": auto.MAX_ATTEMPTS})[0] == "failed; waiting for the files to change"
    _, changed = step(20_000, "fixed", {**state, "attempts": auto.MAX_ATTEMPTS})
    assert step(20_000 + QUIET, "fixed", changed)[0] == "publish"


def test_markers_are_made_and_removed_and_old_ones_stop_blocking(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "BUSY", tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": "abc-1/../x"})))
    auto.main(["busy", "--hook"])
    marker = tmp_path / "claude-abc-1x.busy"                        # nothing from the id can leave the folder
    assert marker.exists()
    now = marker.stat().st_mtime
    assert auto.busy_assistants(now + 60, tmp_path) == ["claude-abc-1x"]
    assert auto.busy_assistants(now + auto.BUSY_STALE_SECONDS + 1, tmp_path) == []
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": "abc-1/../x"})))
    auto.main(["done", "--hook"])
    assert not marker.exists()


def test_only_program_content_counts(tmp_path):
    for path, text in {"app/main.py": "1", "app/static/data/results.json": "1", "app/static/data/map.geojson": "1", "ingestion/a.py": "1",
                       "ingestion/state.json": "1", "scripts/logs/x.py": "1", "data/election.db": "1", ".env": "KEY=1"}.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    assert sorted(auto.trigger_paths(tmp_path)) == ["app/main.py", "app/static/data/map.geojson", "ingestion/a.py"]
    cache = tmp_path / "cache.json"
    first = auto.fingerprint(tmp_path, cache)
    (tmp_path / "app/static/data/results.json").write_text("2", encoding="utf-8")                  # live data
    os.utime(tmp_path / "app/main.py", (1, 1))                                                     # rewritten, same content
    assert auto.fingerprint(tmp_path, cache) == first
    (tmp_path / "app/main.py").write_text("2", encoding="utf-8")
    assert auto.fingerprint(tmp_path, cache) != first


def test_a_assistant_task_blocks_from_its_start_to_its_finish(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "ASSISTANT_CHUNK", 64)                                       # many small reads, so lines cross their edges
    session = tmp_path / "sessions" / "2026" / "rollout.jsonl"
    session.parent.mkdir(parents=True)
    cache = tmp_path / "cache.json"
    event = lambda kind: json.dumps({"timestamp": "t", "type": "event_msg", "payload": {"type": kind}}) + "\n"           # noqa: E731
    talk = json.dumps({"timestamp": "t", "type": "response_item", "payload": {"type": "message", "text": '"type":"event_msg" task_complete ' * 9}}) + "\n"

    def working():
        return auto.assistant_working(session.stat().st_mtime + 1, tmp_path / "sessions", cache)

    def add(text):
        with open(session, "a", encoding="utf-8", newline="") as handle:
            handle.write(text)

    add(event("task_complete") + talk + event("task_started") + talk * 4)
    assert working()                                                                    # a first look finds the start far back
    add(talk)
    assert working()                                                                    # talk that mentions the words changes nothing
    add(event("task_complete")[:20])
    assert working()                                                                    # a half-written line waits
    add(event("task_complete")[20:])
    assert not working()
    add(event("task_started") + talk)
    assert working()
    add(event("turn_aborted"))
    assert not working()
    add(event("task_started"))
    assert not auto.assistant_working(session.stat().st_mtime + auto.BUSY_STALE_SECONDS + 1, tmp_path / "sessions", cache)   # long silent: not blocking
    assert not auto.assistant_working(0, tmp_path / "absent", cache)


def test_a_stalled_step_is_stopped_together_with_what_it_started():
    started = time.monotonic()
    nested = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    with pytest.raises(subprocess.TimeoutExpired):
        auto.run_bounded([sys.executable, "-c", nested], 3)
    assert time.monotonic() - started < 40                          # without stopping the child's child this waits the full minute
    done = auto.run_bounded([sys.executable, "-c", "print('ok')"], 60)
    assert done.returncode == 0 and done.stdout.strip() == "ok"


@pytest.mark.parametrize("name", ["", "../../x"])
def test_marker_names_are_always_plain(tmp_path, monkeypatch, name):
    monkeypatch.setattr(auto, "BUSY", tmp_path)
    auto.main(["busy", name])
    assert [p.parent for p in tmp_path.glob("*.busy")] == [tmp_path]
