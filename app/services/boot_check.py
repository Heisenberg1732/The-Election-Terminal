"""Triggers the candidate-roster/headline-freshness check (see
scripts/daily_election_data_check.md) once per real server boot, instead
of on a fixed schedule — replaces the old hourly cloud routine ("The
Election Terminal") and the daily Windows Scheduled Task, both now
disabled. See CLAUDE.md for what the check itself does; this module is
only responsible for deciding *when* to run it and launching it.

"Once per real boot," not every dev-loop restart: a local marker file
records the last trigger time, and a restart within COOLDOWN_HOURS of
that is treated as a code-reload restart during active development, not
a fresh boot, and is skipped. Restarting the server a dozen times in an
afternoon of coding should not fire this a dozen times.

The check itself runs as a detached OS subprocess, not an asyncio task
tied to the app's event loop — it needs to keep running to completion
(web searches, a test run, a possible commit+push) even after this
uvicorn process is later killed and restarted, which happens constantly
during development.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
MARKER_FILE = SCRIPTS_DIR / ".last_boot_check"
PROMPT_FILE = SCRIPTS_DIR / "daily_election_data_check.md"
LOG_DIR = SCRIPTS_DIR / "logs"
COOLDOWN_HOURS = 20


def _last_run() -> datetime | None:
    if not MARKER_FILE.exists():
        return None
    try:
        return datetime.fromisoformat(MARKER_FILE.read_text().strip())
    except ValueError:
        return None


def maybe_trigger_boot_check() -> bool:
    """Fire-and-forget; returns True if the check was launched, False if
    skipped because it already ran within the cooldown window."""
    # Never on a public website: this launches an unattended AI agent with full permissions on the machine, which belongs on the owner's own computer only
    # (SECURITY_AUDIT.md). BOOT_CHECK_ENABLED=0 also switches it off for a desktop launch.
    from app.services import security

    if security.public_mode() or not security.env_flag("BOOT_CHECK_ENABLED", True):
        return False
    now = datetime.now(timezone.utc)
    last = _last_run()
    if last is not None and now - last < timedelta(hours=COOLDOWN_HOURS):
        return False
    if not PROMPT_FILE.exists():
        return False

    # Written before spawning (not after it completes), so a second restart
    # a minute later — still well inside the same dev session — sees a
    # fresh marker and skips, rather than racing a duplicate run.
    MARKER_FILE.parent.mkdir(parents=True, exist_ok=True)
    MARKER_FILE.write_text(now.isoformat())

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"boot_check_{now.strftime('%Y-%m-%d_%H%M%S')}.log"

    env = dict(os.environ)
    if sys.platform == "win32":
        npm_dir = os.path.join(os.environ.get("APPDATA", ""), "npm")
        env["PATH"] = f"C:\\Program Files\\nodejs;{npm_dir};" + env.get("PATH", "")

    # The npm-installed `claude` is a shim script (.cmd on Windows), not a
    # raw .exe — Windows's CreateProcess (what Popen uses under the hood
    # with shell=False) can't resolve that on its own the way a shell's
    # command lookup can, so it must be resolved to its real path first via
    # shutil.which, which does check PATHEXT-style shim extensions.
    claude_path = shutil.which("claude", path=env["PATH"]) or "claude"

    # An optional extra must never be able to stop the web server from starting: a missing CLI, a permission error or an unwritable log is reported and
    # the check is simply not run (and the cooldown marker written above is removed, since no run happened).
    try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as prompt_f, \
             open(log_path, "w", encoding="utf-8") as log_f:
            subprocess.Popen(
                [claude_path, "-p", "--dangerously-skip-permissions", "--output-format", "text"],
                stdin=prompt_f,
                stdout=log_f,
                stderr=subprocess.STDOUT,
                cwd=str(REPO_ROOT),
                env=env,
            )
    except OSError as exc:
        print(f"Boot check not launched ({exc.__class__.__name__}: {exc}); continuing startup.")
        try:
            MARKER_FILE.unlink()
        except OSError:
            pass
        return False
    return True
