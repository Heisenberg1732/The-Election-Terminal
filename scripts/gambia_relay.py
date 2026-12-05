"""Runs on the owner's laptop during The Gambia's count of 5-6 December 2026: reads The Standard's results file once a minute and copies it to the live server,
which The Standard refuses (app/services/gambia_relay.py says why and how the server uses it). Sends when the figures change, and every five minutes otherwise
so the copy stays recent. Nothing in the project folder changes. Stops by itself when the count window ends or every constituency is declared.

Usage:
  python scripts/gambia_relay.py            keep relaying
  python scripts/gambia_relay.py --once     one reading, one copy
Stop it early by creating the file the first line of its log names.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services import gambia_relay as relay                                            # noqa: E402
from ingestion import build_gambia_presidential_results as build                          # noqa: E402

HOST = "ovh-terminal"
REMOTE = "C:/ElectionTerminal/data/gambia_relay.json"
SSH = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=25"]
STOP = Path(tempfile.gettempdir()) / "gambia_relay.stop"
INTERVAL = 60
HEARTBEAT = 300


def send(payload: dict) -> None:
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "gambia_relay.json"
        copy.write_text(json.dumps(payload), encoding="utf-8")
        subprocess.run(["scp", *SSH, "-q", str(copy), f"{HOST}:{REMOTE}.part"], check=True, capture_output=True, timeout=90)
    subprocess.run(["ssh", *SSH, HOST, f"Move-Item -Force '{REMOTE}.part' '{REMOTE}'"], check=True, capture_output=True, timeout=90)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true")
    once = parser.parse_args().once
    STOP.unlink(missing_ok=True)
    if sys.platform == "win32":                                    # keep the laptop from idling to sleep while this runs (closing the lid still does)
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    print(f"stop file: {STOP}", flush=True)
    sent, sent_at = None, 0.0
    while True:
        now = datetime.now(timezone.utc)
        try:
            feed = build.read_standard()
            if feed:
                payload = relay.to_json(feed, now)
                figures = json.dumps(payload["constituencies"], sort_keys=True)
                if figures != sent or time.time() - sent_at >= HEARTBEAT or once:
                    send(payload)
                    sent, sent_at = figures, time.time()
                    rows = [c for c in feed.constituencies.values() if c.votes]
                    print(f"{now:%H:%M:%S} sent: {len(rows)} constituencies ({sum(c.partial for c in rows)} partial), {sum(sum(c.votes.values()) for c in rows):,} votes", flush=True)
                if all(c.status == "declared" for c in feed.constituencies.values()):
                    print("every constituency is declared: done", flush=True)
                    return 0
        except Exception as problem:                                                     # a missed minute is retried; the relay must outlast it
            print(f"{now:%H:%M:%S} not sent: {type(problem).__name__}: {str(problem)[:300]}", flush=True)
        if once or STOP.exists() or now >= build.POLLS_CLOSE + build.COUNT_WINDOW:
            return 0
        time.sleep(INTERVAL)


if __name__ == "__main__":
    raise SystemExit(main())
