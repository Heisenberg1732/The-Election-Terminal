"""Publishes program changes to the live website by itself. A scheduled task starts "run" every minute (scripts/register_auto_publish.ps1); it then
looks every few seconds until the next start, so work is picked up moments after it finishes.

It publishes (scripts/publish.py, with all its checks and the server's automatic restore) only when
  * program files differ in content from what was last published,
  * they have stayed the same for QUIET_SECONDS,
  * no coding assistant is in the middle of work: no fresh marker in scripts/logs/agent_busy/, and no Assistant task started but not finished (read from
    Assistant's own session records, ~/.assistant/sessions: only the start/finish event types are looked at; an assistant task in any folder counts), and
  * automatic publishing is not paused.
A publish that fails is reported and tried again later, MAX_ATTEMPTS times; after that it waits for the files to change.

    python scripts/auto_publish.py status | pause | resume | run
    python scripts/auto_publish.py busy NAME | done NAME      (assistants; Claude Code calls these through its hooks)
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "server"))
import publish_server as rules  # noqa: E402

LOGS = ROOT / "scripts" / "logs"
BUSY = LOGS / "agent_busy"
STATE = LOGS / "auto_publish_state.json"
PAUSE = LOGS / "publish_pause"
LOG = LOGS / "auto_publish.log"
QUIET_SECONDS = 10                    # after the files stop changing and no assistant is at work
LOOK_EVERY_SECONDS = 4
LOOK_FOR_SECONDS = 55                 # one run of the scheduled task; the next one takes over (and picks up edits to this file)
BUSY_STALE_SECONDS = 45 * 60          # an assistant that stopped without saying so no longer blocks after this
ASSISTANT_SESSIONS = Path.home() / ".assistant" / "sessions"
ASSISTANT_CACHE = LOGS / "assistant_activity.json"
ASSISTANT_EVENTS = {"task_started": True, "task_complete": False, "turn_aborted": False}
ASSISTANT_CHUNK = 4 * 1024 * 1024
ASSISTANT_LOOK_BACK = 256 * 1024 * 1024   # session records grow to hundreds of megabytes; a first look reads back only this far
RETRY_SECONDS = 30 * 60
MAX_ATTEMPTS = 3
TRIGGER_ROOTS = {                     # what starts a publish. Data files that the running program rewrites do not: they travel with the next publish
    "app": {".py", ".js", ".css", ".html", ".geojson", ".png", ".jpg", ".jpeg", ".svg", ".webp", ".ttf", ".webmanifest"},
    "ingestion": {".py"},
    "scripts": {".py", ".ps1"},
    "tests": {".py"},
}
TRIGGER_FILES = ("requirements.txt", "requirements-ingestion.txt", "constraints.txt")


def trigger_paths(root: Path = ROOT):
    for name in TRIGGER_FILES:
        if (root / name).is_file():
            yield name
    for top, suffixes in TRIGGER_ROOTS.items():
        for folder, dirs, names in os.walk(root / top):
            dirs[:] = [d for d in dirs if d not in rules.SKIP_DIRS and d != "logs"]
            for name in names:
                if os.path.splitext(name)[1].lower() in suffixes:
                    path = Path(folder, name).relative_to(root).as_posix()
                    if rules.allowed(path):
                        yield path


def fingerprint(root: Path = ROOT, cache: Path | None = None) -> str:
    """One value for the content of every trigger file: rewriting a file with the same content changes nothing."""
    hasher = rules.Hasher(root, cache or root / "scripts" / "logs" / "auto_publish_hashes.json")
    total = hashlib.sha256()
    for path in sorted(trigger_paths(root)):
        total.update(f"{path}\0{hasher(path)}\n".encode("utf-8"))
    hasher.save()
    return total.hexdigest()


def quick_look(root: Path = ROOT) -> int:
    """Names, sizes and times of every file that could be a trigger: a few hundredths of a second. Only when it changes is the content read again."""
    seen = []

    def walk(folder, suffixes):
        try:
            entries = os.scandir(folder)
        except FileNotFoundError:
            return
        with entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in rules.SKIP_DIRS and entry.name != "logs":
                        walk(entry.path, suffixes)
                elif os.path.splitext(entry.name)[1].lower() in suffixes:
                    stat = entry.stat()
                    seen.append((entry.path, stat.st_size, stat.st_mtime_ns))

    for top, suffixes in TRIGGER_ROOTS.items():
        walk(os.path.join(root, top), suffixes)
    for name in TRIGGER_FILES:
        if (root / name).is_file():
            stat = (root / name).stat()
            seen.append((name, stat.st_size, stat.st_mtime_ns))
    return hash(tuple(sorted(seen)))


def read_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(state: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    temporary = STATE.with_suffix(".new")
    temporary.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(temporary, STATE)


def record_published(value: str) -> None:
    """Called after any successful full publish, by hand or automatic."""
    state = read_state()
    state.update(published=value, published_at=time.time(), failed=None, attempts=0)
    write_state(state)


def busy_assistants(now: float, folder: Path = BUSY) -> list[str]:
    if not folder.is_dir():
        return []
    return sorted(p.stem for p in folder.glob("*.busy") if now - p.stat().st_mtime < BUSY_STALE_SECONDS)


def _last_assistant_event(lines) -> bool | None:
    """True / False when the last start-or-finish event among these record lines is a start / a finish; None when there is none. The event is read from
    the front of a line only, so the same words inside a conversation are not taken for it."""
    found = None
    for line in lines:
        types = re.findall(rb'"type":\s*"([a-z_]+)"', line[:200])[:2]
        if len(types) == 2 and types[0] == b"event_msg" and types[1].decode() in ASSISTANT_EVENTS:
            found = ASSISTANT_EVENTS[types[1].decode()]
    return found


def _assistant_state(path: Path, size: int, known: list | None) -> tuple[bool, int]:
    """(a task is in progress, how far the file has been read). Later looks read only what was added."""
    with open(path, "rb") as handle:
        if known and known[1] <= size:
            handle.seek(known[1])
            added = handle.read(size - known[1])
            complete = added.rfind(b"\n") + 1                       # a line still being written is read next time
            event = _last_assistant_event(added[:complete].split(b"\n"))
            return (known[0] if event is None else event), known[1] + complete
        handle.seek(max(0, size - 1))
        end, position, carry, read_to = size, size, b"", None
        while position > max(0, size - ASSISTANT_LOOK_BACK):
            start = max(0, position - ASSISTANT_CHUNK)
            handle.seek(start)
            block = handle.read(position - start) + carry
            if read_to is None:
                complete = block.rfind(b"\n") + 1
                read_to, block = start + complete, block[:complete]
            first = block.find(b"\n") + 1 if start else 0
            event = _last_assistant_event(block[first:].split(b"\n"))
            if event is not None:
                return event, read_to
            carry, position = block[:first], start
        return False, read_to if read_to is not None else end


def assistant_working(now: float, sessions: Path = ASSISTANT_SESSIONS, cache_file: Path = ASSISTANT_CACHE) -> bool:
    """Is any Assistant task under way? Only records written recently count, so a task that ended without saying so stops blocking."""
    if not sessions.is_dir():
        return False
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    working = False
    for path in sessions.rglob("*.jsonl"):
        try:
            stat = path.stat()
            if now - stat.st_mtime >= BUSY_STALE_SECONDS:
                continue
            busy, read_to = _assistant_state(path, stat.st_size, cache.get(str(path)))
        except OSError:
            working = True                                          # cannot tell: wait
            continue
        cache[str(path)] = [busy, read_to]
        working = working or busy
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(cache), encoding="utf-8")
    return working


def assistants_at_work(now: float) -> list[str]:
    return busy_assistants(now) + (["an assistant task"] if assistant_working(now) else [])


def decide(now: float, current: str, state: dict, busy: list[str], paused: bool) -> tuple[str, dict]:
    """What to do this minute ("publish" or why not), and the state to remember."""
    state = dict(state)
    if state.get("seen") != current:
        state.update(seen=current, since=now)
    if paused:
        return "paused", state
    if current == state.get("published"):
        return "up to date", state
    if busy:
        state["since"] = now                      # the quiet period starts when the work is over
        return "an assistant is working: " + ", ".join(busy), state
    if now - state["since"] < QUIET_SECONDS:
        return "waiting for the changes to settle", state
    if current == state.get("failed"):
        if state.get("attempts", 0) >= MAX_ATTEMPTS:
            return "failed; waiting for the files to change", state
        if now - state.get("failed_at", 0) < RETRY_SECONDS:
            return "failed; will try again later", state
    return "publish", state


def run_bounded(command, timeout: float, **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run with captured text that really ends at the time limit: the step and everything it started are stopped. (subprocess.run alone stops
    only the first process on Windows, then waits for ever on the output of those it started.)"""
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                          **kwargs) as process:
        try:
            out, err = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            process.kill()
            process.communicate(timeout=30)
            raise
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def log(text: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > 2_000_000:
        os.replace(LOG, LOG.with_suffix(".old.log"))
    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")


def notify(title: str, text: str) -> None:
    """A Windows notification; never lets a failure to notify stop anything."""
    safe = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "&apos;")[:200]  # noqa: E731
    script = (
        "[void][Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime];"
        "[void][Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime];"
        "$x=New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$x.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{safe(title)}</text><text>{safe(text)}</text></binding></visual></toast>');"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')"
        ".Show((New-Object Windows.UI.Notifications.ToastNotification $x))"
    )
    try:
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode()],
                       capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"notification not shown: {exc}")


def changed_summary() -> str:
    result = subprocess.run(["git", "-c", "core.quotepath=false", "status", "--porcelain", "-uall"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    names = [line[3:].strip().strip('"').rsplit("/", 1)[-1] for line in result.stdout.splitlines()]
    if not names:
        return "program files"
    return ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")


def run_once(memo: dict) -> str:
    """One look; publishes if it is time. `memo` carries the last content fingerprint from look to look."""
    now = time.time()
    look = quick_look()
    if memo.get("look") != look:
        memo.update(look=look, current=fingerprint())
    current = memo["current"]
    action, state = decide(now, current, read_state(), assistants_at_work(now), PAUSE.exists())
    write_state(state)
    if action != "publish":
        return action
    began = time.time()
    summary = changed_summary()
    log(f"publishing: {summary}")
    environment = dict(os.environ, PYTHONIOENCODING="utf-8", GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    python = ROOT / ".venv" / "Scripts" / "python.exe"
    try:
        # CREATE_NO_WINDOW gives the publish one hidden console that everything it starts shares: nothing flashes on screen.
        result = run_bounded([str(python), str(ROOT / "scripts" / "publish.py"), "-m", f"Auto-publish: {summary}"], 25 * 60, cwd=ROOT, env=environment,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        output, code = result.stdout + result.stderr, result.returncode
    except subprocess.TimeoutExpired:
        output, code = "STOPPED: publishing took too long", 1
    log(f"publish output (took {time.time() - began:.0f} s):\n" + output.rstrip())
    if code == 0:
        record_published(current)             # what was there when this publish began: anything edited since is published next
        notify("Website updated", summary)
        return "published"
    state = read_state()
    attempts = state.get("attempts", 0) + 1 if state.get("failed") == current else 1
    state.update(failed=current, failed_at=time.time(), attempts=attempts)
    write_state(state)
    reason = (re.search(r"STOPPED: (.+)", output) or re.search(r"(.+)\s*$", output.strip()))
    if attempts in (1, MAX_ATTEMPTS):
        notify("Website NOT updated", (reason.group(1) if reason else "see the log") + " (scripts\\logs\\auto_publish.log)")
    return "failed"


def main(argv) -> int:
    command = argv[0] if argv else "status"
    BUSY.mkdir(parents=True, exist_ok=True)
    if command in ("busy", "done"):
        name = argv[1] if len(argv) > 1 else ""
        if name == "--hook":                      # Claude Code: the session id arrives as JSON on standard input
            try:
                name = "claude-" + str(json.load(sys.stdin).get("session_id", "session"))
            except ValueError:
                name = "claude-session"
        name = re.sub(r"[^A-Za-z0-9_-]", "", name)[:80] or "assistant"
        marker = BUSY / f"{name}.busy"
        if command == "busy":
            marker.write_text(datetime.now().isoformat(), encoding="utf-8")
        else:
            marker.unlink(missing_ok=True)
        return 0
    if command == "pause":
        PAUSE.write_text(datetime.now().isoformat(), encoding="utf-8")
        print("Automatic publishing is paused. Resume with: python scripts/auto_publish.py resume")
    elif command == "resume":
        PAUSE.unlink(missing_ok=True)
        print("Automatic publishing is on.")
    elif command == "run":
        memo, until = {}, time.monotonic() + LOOK_FOR_SECONDS
        try:
            while run_once(memo) not in ("published", "failed") and time.monotonic() < until:
                time.sleep(LOOK_EVERY_SECONDS)
        except Exception as exc:                  # a scheduled task has nowhere else to say it
            log(f"ERROR {type(exc).__name__}: {exc}")
            return 1
    elif command == "status":
        now = time.time()
        action, _ = decide(now, fingerprint(), read_state(), assistants_at_work(now), PAUSE.exists())
        state = read_state()
        last = datetime.fromtimestamp(state["published_at"]).strftime("%Y-%m-%d %H:%M") if state.get("published_at") else "never"
        print(f"now: {'ready to publish' if action == 'publish' else action}\nlast published: {last}\nlog: {LOG}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
