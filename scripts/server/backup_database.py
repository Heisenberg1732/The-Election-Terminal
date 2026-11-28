"""Daily database backup on the server (scheduled task "ElectionTerminalBackup", run as SYSTEM).

Copies data/election.db with SQLite's own backup (consistent while the program runs), checks the copy, compresses it and keeps the newest KEEP files in backups/.
The server's database uses write-ahead logging (enable_wal.ps1), so the program keeps writing while the copy is read; the log records how long that took.

To restore: stop the program (task "ElectionTerminal") and any python using the database, DELETE data/election.db-wal and data/election.db-shm if present
(left in place they would be replayed onto the restored file), unpack the chosen backups/election-*.db.gz over data/election.db, start the program again.
"""
import gzip
import hashlib
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(r"C:\ElectionTerminal")
SOURCE = ROOT / "data" / "election.db"
FOLDER = ROOT / "backups"
KEEP = 7
CHUNK = 8 * 1024 * 1024


def log(message):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}"
    print(line, flush=True)
    with open(FOLDER / "backup.log", "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def digest(handle):
    total = hashlib.sha256()
    for block in iter(lambda: handle.read(CHUNK), b""):
        total.update(block)
    return total.hexdigest()


def main():
    FOLDER.mkdir(exist_ok=True)
    copy = FOLDER / "in-progress.db"
    packed = FOLDER / "in-progress.db.gz"
    for leftover in (copy, packed):
        leftover.unlink(missing_ok=True)
    needed, free = SOURCE.stat().st_size * 2, shutil.disk_usage(FOLDER).free
    if free < needed:
        raise RuntimeError(f"not enough free disk: {free // 2**30} GB free, {needed // 2**30} GB needed")

    started = time.time()
    source = sqlite3.connect(f"file:{SOURCE.as_posix()}?mode=ro", uri=True, timeout=120)
    target = sqlite3.connect(copy)
    try:
        source.backup(target)
    finally:
        source.close()
    copied = time.time() - started
    result = target.execute("pragma quick_check").fetchone()[0]
    target.close()
    if result != "ok":
        raise RuntimeError(f"the copy failed its integrity check: {result}")

    with open(copy, "rb") as plain, gzip.open(packed, "wb", compresslevel=6) as zipped:
        shutil.copyfileobj(plain, zipped, CHUNK)
    with open(copy, "rb") as plain, gzip.open(packed, "rb") as zipped:
        if digest(plain) != digest(zipped):
            raise RuntimeError("the compressed backup does not match the copy")
    final = FOLDER / f"election-{datetime.now():%Y%m%d-%H%M}.db.gz"
    packed.replace(final)
    copy.unlink()
    for old in sorted(FOLDER.glob("election-*.db.gz"))[:-KEEP]:
        old.unlink()
    log(f"OK {final.name}: {final.stat().st_size // 2**20} MB, database read in {copied:.0f} s, {time.time() - started:.0f} s in all, {len(list(FOLDER.glob('election-*.db.gz')))} kept")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"FAILED {type(exc).__name__}: {exc}")
        sys.exit(1)
