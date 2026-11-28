"""Versioned data generations for the static election data (CODEBASE_AUDIT.md A23).

`ingestion.atomic_write.atomic_write_json` makes ONE file replacement atomic, but a builder that publishes several related files in sequence (geometry, results, sources)
leaves a window in which a request sees the new geometry with the old results. A *generation* closes that window:

  1. every file of a group is written to a staging directory and validated (JSON parses, plus an optional caller check across the whole set);
  2. the staging directory is renamed to .generations/<group>/<generation id>/ -- nothing serves it yet;
  3. ONE small manifest, .generations/<group>/ACTIVE.json, is replaced with os.replace. That is the activation: a reader that resolves a file afterwards gets the new
     generation, a reader before it gets the old one, and no reader gets a mixture, because a group's files are only ever resolved through that one manifest;
  4. the last few generations are kept, so `rollback` re-activates the previous one, and a crash or validation failure before step 3 leaves the old generation active.

The server resolves /static/data/<file> through `resolve` (app/main.py) and multi-file server-side reads use `snapshot`. Builders may keep writing the plain files as a
compatibility copy for anything that still reads the directory directly; those readers keep today's per-file guarantee, nothing weaker.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

SCHEMA = 1
KEEP_GENERATIONS = 3                         # active + previous (rollback) + one more, so a reader mid-request is never racing a deletion
READ_RETRIES = 8
REPLACE_RETRY_SECONDS = 3.0                 # how long activation retries when a reader momentarily holds the manifest open (Windows)
STAGING_MAX_AGE_SECONDS = 3600               # an abandoned staging directory (interrupted publish) older than this is removed by the next publish
JSON_SUFFIXES = (".json", ".geojson")


class PublishError(Exception):
    """The generation was NOT activated; the previously active generation (if any) is untouched."""


def _serialize(value: Any) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


class Snapshot:
    """A fixed view of one group's active generation: every read comes from that generation even if a newer one is activated meanwhile."""

    def __init__(self, group: str, generation: str, directory: Path, files: Mapping[str, Mapping[str, Any]]):
        self.group, self.generation, self.directory, self.files = group, generation, directory, dict(files)

    def path(self, relpath: str) -> Path:
        if relpath not in self.files:
            raise KeyError(relpath)
        return self.directory / relpath

    def read_bytes(self, relpath: str) -> bytes:
        return self.path(relpath).read_bytes()

    def read_json(self, relpath: str) -> Any:
        return json.loads(self.read_bytes(relpath).decode("utf-8"))


class GenerationStore:
    def __init__(self, data_root: Path | str, keep: int = KEEP_GENERATIONS):
        self.data_root = Path(data_root)
        self.base = self.data_root / ".generations"
        self.keep = max(2, keep)
        self._lock = threading.Lock()
        self._index_signature: tuple | None = None
        self._index: dict[str, tuple[str, str]] = {}

    # ---- paths -------------------------------------------------------------------------------------------------------------------------------------------
    def _group_dir(self, group: str) -> Path:
        if not group or "/" in group or "\\" in group or group.startswith("."):
            raise ValueError(f"invalid group name {group!r}")
        return self.base / group

    def _manifest_path(self, group: str) -> Path:
        return self._group_dir(group) / "ACTIVE.json"

    @staticmethod
    def _check_relpath(relpath: str) -> None:
        parts = Path(relpath).parts
        if (not parts or relpath.startswith(("/", "\\")) or ":" in relpath or Path(relpath).is_absolute() or Path(relpath).drive
                or ".." in parts or any(p.startswith(".") for p in parts)):
            raise ValueError(f"invalid file path {relpath!r}")

    # ---- publish -----------------------------------------------------------------------------------------------------------------------------------------
    def publish(self, group: str, files: Mapping[str, Any], *, validate: Callable[[dict[str, Any]], None] | None = None, meta: Mapping[str, Any] | None = None) -> str:
        """Stage, validate and atomically activate a complete set of files. Returns the new generation id. Raises PublishError and leaves the old generation active
        if anything fails before the manifest is replaced."""
        if not files:
            raise PublishError("a generation needs at least one file")
        group_dir = self._group_dir(group)
        for relpath in files:
            self._check_relpath(relpath)
        # Sortable by creation time (the nanosecond part orders two publishes in the same second), unique by the random suffix.
        generation = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + f"{time.time_ns() % 10**9:09d}" + "-" + uuid.uuid4().hex[:8]
        with self._lock:
            group_dir.mkdir(parents=True, exist_ok=True)
            self._remove_abandoned_staging(group_dir)
            staging = group_dir / f".staging-{generation}"
            try:
                parsed: dict[str, Any] = {}
                manifest_files: dict[str, dict[str, Any]] = {}
                for relpath, value in files.items():
                    data = _serialize(value)
                    target = staging / relpath
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    if relpath.endswith(JSON_SUFFIXES):
                        try:
                            parsed[relpath] = json.loads(data.decode("utf-8"))
                        except ValueError as exc:
                            raise PublishError(f"{relpath} is not valid JSON: {exc}") from exc
                    manifest_files[relpath] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
                if validate is not None:
                    try:
                        validate(parsed)
                    except PublishError:
                        raise
                    except Exception as exc:
                        raise PublishError(f"validation failed: {exc}") from exc
                final = group_dir / generation
                os.replace(staging, final)
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise
            previous = self.active(group)
            manifest = {
                "schema": SCHEMA, "group": group, "generation": generation, "activated_utc": datetime.now(timezone.utc).isoformat(),
                "previous": previous["generation"] if previous else None, "files": manifest_files, "meta": dict(meta or {}),
            }
            self._write_manifest(group, manifest)                                  # <- the activation point
            self._prune(group, keep_extra=manifest["previous"])
        return generation

    def _write_manifest(self, group: str, manifest: Mapping[str, Any]) -> None:
        path = self._manifest_path(group)
        tmp = path.with_name(f".ACTIVE.{uuid.uuid4().hex[:8]}.tmp")
        try:
            tmp.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            # On Windows os.replace fails with PermissionError while a reader has the manifest open; readers hold it for microseconds, so retry briefly.
            deadline = time.monotonic() + REPLACE_RETRY_SECONDS
            while True:
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.005)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _remove_abandoned_staging(self, group_dir: Path) -> None:
        now = time.time()
        for child in group_dir.glob(".staging-*"):
            try:
                if now - child.stat().st_mtime > STAGING_MAX_AGE_SECONDS:
                    shutil.rmtree(child, ignore_errors=True)
            except OSError:
                pass

    def _prune(self, group: str, keep_extra: str | None) -> None:
        group_dir = self._group_dir(group)
        active = self.active(group)
        generations = self.generations(group)
        protected = {active["generation"] if active else None, keep_extra}
        for old in generations[: max(0, len(generations) - self.keep)]:
            if old not in protected:
                shutil.rmtree(group_dir / old, ignore_errors=True)

    # ---- read --------------------------------------------------------------------------------------------------------------------------------------------
    def active(self, group: str) -> dict[str, Any] | None:
        path = self._manifest_path(group)
        for attempt in range(READ_RETRIES):
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return None                                                            # never published (or removed): a real absence, not a race
            except (PermissionError, ValueError):                                      # being replaced right now (Windows) / momentarily unreadable: look again
                time.sleep(0.003 * (attempt + 1))
            except OSError:
                return None
        return None

    def generations(self, group: str) -> list[str]:
        """Existing generation ids, oldest first (ids sort chronologically)."""
        group_dir = self._group_dir(group)
        if not group_dir.is_dir():
            return []
        return sorted(p.name for p in group_dir.iterdir() if p.is_dir() and not p.name.startswith("."))

    def snapshot(self, group: str) -> Snapshot | None:
        for _ in range(3):                                                             # a newer activation may prune the generation just named: re-read the manifest
            manifest = self.active(group)
            if manifest is None:
                return None
            directory = self._group_dir(group) / manifest["generation"]
            if directory.is_dir():
                return Snapshot(group, manifest["generation"], directory, manifest["files"])
        return None

    def rollback(self, group: str) -> str:
        """Re-activate the previous generation (the one the active manifest names, if it still exists). Returns its id."""
        with self._lock:
            manifest = self.active(group)
            if manifest is None or not manifest.get("previous") or not (self._group_dir(group) / manifest["previous"]).is_dir():
                raise PublishError(f"no previous generation to roll back to for {group!r}")
            previous = manifest["previous"]
            prior_manifest_files = {}
            directory = self._group_dir(group) / previous
            for path in directory.rglob("*"):
                if path.is_file():
                    data = path.read_bytes()
                    prior_manifest_files[path.relative_to(directory).as_posix()] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
            self._write_manifest(group, {
                "schema": SCHEMA, "group": group, "generation": previous, "activated_utc": datetime.now(timezone.utc).isoformat(),
                "previous": None, "files": prior_manifest_files, "meta": {"rolled_back_from": manifest["generation"]},
            })
            return previous

    # ---- resolve (what the web server uses) --------------------------------------------------------------------------------------------------------------
    def _signature(self) -> tuple:
        if not self.base.is_dir():
            return ()
        sig = []
        for group_dir in sorted(self.base.iterdir()):
            manifest = group_dir / "ACTIVE.json"
            try:
                st = manifest.stat()
                sig.append((group_dir.name, st.st_mtime_ns, st.st_size))
            except OSError:
                continue
        return tuple(sig)

    def _refresh_index(self) -> None:
        signature = self._signature()
        if signature == self._index_signature:
            return
        index: dict[str, tuple[str, str]] = {}
        for group, _mtime, _size in signature:
            manifest = self.active(group)
            if manifest:
                for relpath in manifest["files"]:
                    index[relpath] = (group, manifest["generation"])
        self._index, self._index_signature = index, signature

    def resolve(self, relpath: str) -> tuple[Path, str, str] | None:
        """(file path, generation id, sha256) for a file owned by an active generation, else None (the caller then falls back to the plain file)."""
        self._refresh_index()
        owner = self._index.get(relpath)
        if owner is None:
            return None
        group, generation = owner
        manifest = self.active(group)
        if manifest is None or manifest["generation"] != generation:                # activated again between index and read: take the new one
            self._index_signature = None
            self._refresh_index()
            owner = self._index.get(relpath)
            if owner is None:
                return None
            group, generation = owner
            manifest = self.active(group)
            if manifest is None:
                return None
        path = self._group_dir(group) / manifest["generation"] / relpath
        if not path.is_file():
            return None
        return path, manifest["generation"], manifest["files"][relpath]["sha256"]


_DEFAULT: GenerationStore | None = None


def default_store() -> GenerationStore:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = GenerationStore(Path(__file__).resolve().parent.parent / "static" / "data")
    return _DEFAULT
