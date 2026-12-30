"""The server's half of "publish" (scripts/publish.py runs it over SSH). Also holds the file rules both halves share.

A file moves from the laptop to the server by comparing three versions: the laptop's, the server's, and the one last published (publish/manifest.json):
  * the server has no such file                      -> send it
  * laptop and server are equal                      -> nothing to do
  * the laptop has not changed it since last publish -> keep the server's (it may have rewritten it: live results)
  * only the laptop changed it                       -> send it
  * both changed it                                  -> leave the server's and say so (override: --overwrite PATH)
Files under data/ (database and working data) are only ever added, never replaced or deleted; the database itself is never touched.
Replaced files are saved in publish/rollback/ and put back if the program does not come up healthy.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

CODE_TOPS = ("app", "ingestion", "scripts", "tests")
TOP_FILE_SUFFIXES = (".txt", ".json", ".toml", ".ini", ".md", ".cfg")
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_PREFIXES = (
    "ingestion/ak_raw/", "ingestion/wikipedia_cache/", "scripts/logs/", "data/backups/", "data/us_office_portraits/", "data/us_studio_portraits/",
    "data/us_public_portraits/",
    "data/boundaries/census_areawater/",   # raw Census downloads of build_state_lakes (800 MB); the server only needs the file built from them
    "data/portrait_framing_backup/",
)
SKIP_FILES = {"data/metternich/anthropic_account.json", "scripts/daily_election_data_check.md", "scripts/.last_boot_check", "server.env",
              "data/certified_results_status.json", "data/early_vote_collector.lock"}   # each machine's own record of its own work
SKIP_TOP_PREFIXES = ("civicapi_", "server_", "bash_", "mcp_", "ps_")
CODE_SUFFIXES = {".py", ".js", ".css", ".html", ".ps1", ".toml", ".ini", ".sh", ".yml"}
PIP_FILES = {"requirements.txt", "requirements-ingestion.txt", "constraints.txt"}
KEEP_ROLLBACKS = 5
LOCK_STALE_SECONDS = 20 * 60


def allowed(path: str) -> bool:
    """True when a project-relative path (forward slashes) may be published at all."""
    parts = path.split("/")
    if not path or path.startswith("/") or "\\" in path or ":" in path or any(p in ("", ".", "..") or p in SKIP_DIRS for p in parts):
        return False
    name = parts[-1].lower()
    if name.startswith(".env") or name.endswith((".log", ".tmp", ".pyc")) or ".bak" in name:
        return False
    if path in SKIP_FILES or path.startswith(SKIP_PREFIXES):
        return False
    if len(parts) == 1:
        return name.endswith(TOP_FILE_SUFFIXES) and not name.startswith(SKIP_TOP_PREFIXES)
    if parts[0] == "data":
        return not path.startswith("data/election.db") and not name.endswith((".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite3"))
    return parts[0] in CODE_TOPS


def is_data(path: str) -> bool:
    return path.startswith("data/")


def deletable(path: str) -> bool:
    """Only program files are removed from the server when they disappear from the laptop; data and pictures stay."""
    return path.split("/")[0] in CODE_TOPS and not path.startswith("app/static/data/") and Path(path).suffix.lower() in CODE_SUFFIXES


def needs_restart(paths) -> bool:
    """Page code (templates, static files) is picked up by the next request; program code and packages need a restart."""
    for path in paths:
        if path in PIP_FILES or (path.startswith("ingestion/") and path.endswith(".py")):
            return True
        if path.startswith("app/") and not path.startswith(("app/static/", "app/templates/")):
            return True
    return False


def decide(local: str, server: str | None, base: str | None) -> str:
    if server is None:
        return "send"
    if local == server:
        return "same"
    if local == base:
        return "keep"
    if server == base:
        return "send"
    return "conflict"


class Hasher:
    """SHA-256 of files, remembered by size and modification time."""

    def __init__(self, root: Path, cache_file: Path | None = None):
        self.root, self.cache_file = root, cache_file
        try:
            self.cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file else {}
        except (OSError, ValueError):
            self.cache = {}

    def __call__(self, path: str) -> str | None:
        try:
            full = self.root / path
            stat = full.stat()
        except OSError:
            return None
        known = self.cache.get(path)
        if known and known[0] == stat.st_size and known[1] == stat.st_mtime_ns:
            return known[2]
        digest = hashlib.sha256()
        with open(full, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        self.cache[path] = [stat.st_size, stat.st_mtime_ns, digest.hexdigest()]
        return self.cache[path][2]

    def save(self):
        if self.cache_file:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps(self.cache), encoding="utf-8")


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# Windows: restarting the program and checking it
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
RESTART_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$all = @(Get-CimInstance Win32_Process)
$ids = New-Object System.Collections.Generic.List[int]
$all | Where-Object { $_.ProcessId -ne $PID -and ($_.CommandLine -like '*run_server.ps1*' -or $_.CommandLine -like '*uvicorn app.main:app*') } | ForEach-Object { $ids.Add([int]$_.ProcessId) }
for ($i = 0; $i -lt $ids.Count; $i++) {
    # Windows reuses process numbers: a process is this one's child only if it started after it. The secure-login service is never ours to stop.
    $parent = $all | Where-Object { $_.ProcessId -eq $ids[$i] } | Select-Object -First 1
    $all | Where-Object { $_.ParentProcessId -eq $ids[$i] -and $_.CreationDate -ge $parent.CreationDate -and $_.Name -notlike 'ssh*' -and -not $ids.Contains([int]$_.ProcessId) } |
        ForEach-Object { $ids.Add([int]$_.ProcessId) }
}
Stop-ScheduledTask -TaskName 'ElectionTerminal'
foreach ($id in $ids) { if ($id -ne $PID) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue } }
foreach ($try in 1..30) { if (-not (Get-NetTCPConnection -LocalPort 8000, 8001 -State Listen -ErrorAction SilentlyContinue)) { break }; Start-Sleep -Seconds 1 }
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { throw 'the old program is still holding port 8000' }
Start-ScheduledTask -TaskName 'ElectionTerminal'
"""


def windows_restart() -> None:
    encoded = base64.b64encode(("$ProgressPreference = 'SilentlyContinue'\n" + RESTART_SCRIPT).encode("utf-16-le")).decode()
    run = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], capture_output=True, text=True, timeout=180)
    if run.returncode != 0:
        raise RuntimeError("restart failed: " + (run.stderr or run.stdout)[-600:])


def _answers() -> bool:
    try:
        for path in ("/", "/static/js/map_app.js"):
            with urllib.request.urlopen("http://127.0.0.1:8000" + path, timeout=15) as response:
                if response.status != 200:
                    return False
        return True
    except OSError:
        return False


def windows_health(root: Path, restarted: bool) -> bool:
    """Home page and main script answer, and (after a restart) still do so a little later without the program having stopped in between."""
    stops = root / "logs" / "restarts.log"
    before = stops.stat().st_size if stops.exists() else 0
    deadline = time.time() + (180 if restarted else 30)
    while not _answers():
        if time.time() > deadline:
            return False
        time.sleep(3)
    if restarted:
        time.sleep(10)
    return _answers() and (stops.stat().st_size if stops.exists() else 0) == before


def windows_pip(root: Path) -> None:
    run = subprocess.run([str(root / ".venv" / "Scripts" / "python.exe"), "-m", "pip", "install", "--disable-pip-version-check", "-q",
                          "-r", "requirements-ingestion.txt", "-c", "constraints.txt"], cwd=root, capture_output=True, text=True, timeout=900)
    if run.returncode != 0:
        raise RuntimeError("installing packages failed: " + run.stderr[-800:])


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# Plan and apply
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
class Server:
    def __init__(self, root: Path, restart=windows_restart, health=windows_health, pip=windows_pip):
        self.root = Path(root)
        self.home = self.root / "publish"
        self.manifest_file = self.home / "manifest.json"
        self.restart, self.health, self.pip = restart, health, pip
        self.hash = Hasher(self.root, self.home / "hash_cache.json")

    def _manifest(self) -> dict | None:
        try:
            return json.loads(self.manifest_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def _save_manifest(self, manifest: dict) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        temporary = self.manifest_file.with_suffix(".new")
        temporary.write_text(json.dumps(manifest), encoding="utf-8")
        os.replace(temporary, self.manifest_file)

    def initial_manifest(self, files: dict) -> dict:
        """The first publish: what counts as "last published" is what was copied to the server when it was set up. A file the program has rewritten
        since then belongs to the server, so the laptop's present version is recorded for it (unchanged on the laptop means: keep the server's)."""
        marker_path = self.root / "logs"
        marker = marker_path.stat().st_ctime if marker_path.exists() else time.time()
        manifest = {}
        for path, local in files.items():
            if is_data(path):
                continue
            server = self.hash(path)
            if server is not None:
                manifest[path] = server if (self.root / path).stat().st_mtime <= marker else local
        return manifest

    def plan(self, inventory: dict) -> dict:
        files, only, overwrite = inventory["files"], inventory.get("only") or [], set(inventory.get("overwrite") or [])
        manifest = self._manifest()
        if manifest is None:
            manifest = self.initial_manifest(files)
            self._save_manifest(manifest)
        send, same, delete, conflicts, kept = {}, {}, {}, [], []
        for path, local in files.items():
            if not allowed(path):
                continue
            if is_data(path):
                if not (self.root / path).exists():
                    send[path] = {"sha": local, "expect": None}
                continue
            server = self.hash(path)
            action = decide(local, server, manifest.get(path))
            if path in overwrite and action in ("keep", "conflict"):
                action = "send"
            if action == "send":
                send[path] = {"sha": local, "expect": server}
            elif action == "same":
                same[path] = local
            elif action == "conflict":
                conflicts.append(path)
            else:
                kept.append(path)
        for path, base in manifest.items():
            in_scope = not only or any(path == o or path.startswith(o.rstrip("/") + "/") for o in only)
            if path not in files and in_scope and allowed(path) and deletable(path) and self.hash(path) == base:
                delete[path] = base
        self.hash.save()
        return {"send": send, "same": same, "delete": delete, "conflicts": sorted(conflicts), "kept": len(kept),
                "restart": needs_restart([*send, *delete]), "pip": bool(PIP_FILES & set(send))}

    def apply(self, package: Path, force_restart: bool = False) -> dict:
        self.home.mkdir(parents=True, exist_ok=True)
        lock = self.home / "lock"
        if lock.exists() and time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS:
            lock.unlink()
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            return {"ok": False, "message": "another publish is running on the server"}
        try:
            return self._apply(package, force_restart)
        finally:
            lock.unlink(missing_ok=True)

    def _apply(self, package: Path, force_restart: bool) -> dict:
        rollback = self.home / "rollback" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        replaced, added, skipped, done = [], [], [], []
        with tarfile.open(package) as tar:
            plan = json.load(tar.extractfile("plan.json"))
            restart = force_restart or needs_restart([*plan["send"], *plan["delete"]])
            pip = bool(PIP_FILES & set(plan["send"]))
            for path in [*plan["send"], *plan["delete"]]:
                if not allowed(path) or (path in plan["delete"] and not deletable(path)):
                    return {"ok": False, "message": f"refused path in the package: {path}"}
            try:
                for path, entry in plan["send"].items():
                    target = self.root / path
                    current = self.hash(path)
                    if current != entry["expect"] or (is_data(path) and target.exists()):
                        skipped.append(path)           # the program rewrote it while this publish was being prepared
                        continue
                    member = tar.getmember("files/" + path)
                    data = tar.extractfile(member).read()
                    if current is not None:
                        (rollback / path).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(target, rollback / path)
                        replaced.append(path)
                    else:
                        added.append(path)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temporary = target.with_name(target.name + ".publish-tmp")
                    temporary.write_bytes(data)
                    os.utime(temporary, (member.mtime, member.mtime))
                    for attempt in range(10):
                        try:
                            os.replace(temporary, target)
                            break
                        except PermissionError:        # Windows refuses while the program has the file open; it lets go within moments
                            if attempt == 9:
                                temporary.unlink(missing_ok=True)
                                raise
                            time.sleep(0.5)
                    done.append(path)
                for path, expect in plan["delete"].items():
                    if self.hash(path) != expect:
                        skipped.append(path)
                        continue
                    (rollback / path).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(self.root / path, rollback / path)
                    (self.root / path).unlink()
                    replaced.append(path)
                if pip:
                    self.pip(self.root)
                if restart:
                    self.restart()
                if not self.health(self.root, restart):
                    raise RuntimeError("the website did not come up healthy")
            except Exception as exc:
                return {"ok": False, "message": f"{exc}", "rolled_back": self._roll_back(rollback, replaced, added, restart, pip)}
        manifest = self._manifest() or {}
        for path, sha in plan["same"].items():
            manifest[path] = sha
        for path in done:
            if not is_data(path):
                manifest[path] = plan["send"][path]["sha"]
        for path in plan["delete"]:
            if path not in skipped:
                manifest.pop(path, None)
        self._save_manifest(manifest)
        self.hash.save()
        for old in sorted((self.home / "rollback").glob("*"))[:-KEEP_ROLLBACKS]:
            shutil.rmtree(old, ignore_errors=True)
        return {"ok": True, "sent": len(done), "deleted": len([p for p in plan["delete"] if p not in skipped]), "skipped": skipped,
                "restarted": restart, "packages": pip}

    def _roll_back(self, rollback: Path, replaced: list, added: list, restart: bool, pip: bool) -> str:
        try:
            for path in added:
                (self.root / path).unlink(missing_ok=True)
            for path in replaced:
                (self.root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(rollback / path, self.root / path)
            if pip:
                self.pip(self.root)
            if restart:
                self.restart()
            if not self.health(self.root, restart):
                return "previous files restored, but the website is STILL not healthy"
            return "previous files restored; the website is running the earlier version"
        except Exception as exc:
            return f"COULD NOT restore completely: {exc} (saved files: {rollback})"


def main(argv) -> int:
    root = Path(__file__).resolve().parent.parent            # this file runs from <root>/publish/
    server = Server(root)
    command, argument = argv[0], Path(argv[1])
    if command == "plan":
        result = server.plan(json.loads(argument.read_text(encoding="utf-8")))
    elif command == "apply":
        result = server.apply(argument, force_restart="--restart" in argv)
        if "--id" in argv:                     # also left in a file, so the laptop can read it if its connection drops while the program restarts
            (server.home / f"result-{int(argv[argv.index('--id') + 1])}.json").write_text(json.dumps(result), encoding="utf-8")
            for old in sorted(server.home.glob("result-*.json"))[:-10]:
                old.unlink()
    else:
        raise SystemExit("use: plan <inventory.json> | apply <package.tar.gz> [--restart] [--id number]")
    print("PUBLISH-RESULT " + json.dumps(result), flush=True)
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
