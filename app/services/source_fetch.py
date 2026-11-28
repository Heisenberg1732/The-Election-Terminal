"""Fetch-side safety for the 2026 all-states scrapers (improvements.txt 2026-10-22 plan, Stage B / Sections 7, 8, 10).

  * `SourcePolicy`   -- only reviewed HTTPS hosts (and only reviewed redirect destinations) may be fetched; URLs are never derived from result labels;
  * `SingleFlight`   -- concurrent requests for the same source payload share ONE download;
  * `CycleCache`     -- one fetch per source payload per update cycle, bounded in size, revalidated when the source generation changes;
  * `RawArchive`     -- the raw response is kept (hash, retrieval time, bounded retention) so a bad batch can be replayed or rolled back; nothing personal is collected.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Iterable
from urllib.parse import urlparse


class DisallowedSource(ValueError):
    pass


class SourcePolicy:
    def __init__(self, allowed_hosts: Iterable[str]):
        self.allowed_hosts = frozenset(h.lower() for h in allowed_hosts)

    def check(self, url: str) -> str:
        parts = urlparse(url)
        if parts.scheme != "https":
            raise DisallowedSource(f"only HTTPS sources are allowed: {url}")
        host = (parts.hostname or "").lower()
        if host not in self.allowed_hosts:
            raise DisallowedSource(f"host {host!r} is not a reviewed source host")
        if parts.username or parts.password:
            raise DisallowedSource("credentials in a source URL are not allowed")
        return url

    def check_redirect_chain(self, urls: Iterable[str]) -> None:
        """Every hop of a redirect chain must itself be a reviewed destination."""
        for url in urls:
            self.check(url)


class SingleFlight:
    """Concurrent callers asking for the same key share one in-flight call. The slot is freed when it settles, so a failure can be retried."""

    def __init__(self) -> None:
        self._inflight: dict[str, asyncio.Task] = {}
        self.calls = 0

    async def run(self, key: str, factory: Callable[[], Awaitable]):
        task = self._inflight.get(key)
        if task is None:
            self.calls += 1
            task = asyncio.ensure_future(factory())
            self._inflight[key] = task
            task.add_done_callback(lambda _t, k=key: self._inflight.pop(k, None))
        return await asyncio.shield(task)


class CycleCache:
    """key -> value for the current update cycle. `generation` changes when the source reports a new publication (ETag, Last-Modified, a hash) or the cycle rolls over;
    an entry from another generation is never served. Bounded by entry count (oldest evicted)."""

    def __init__(self, max_entries: int = 64):
        self.max_entries = max_entries
        self._data: OrderedDict[str, tuple[str, object]] = OrderedDict()
        self._flight = SingleFlight()

    async def get(self, key: str, generation: str, factory: Callable[[], Awaitable]):
        hit = self._data.get(key)
        if hit is not None and hit[0] == generation:
            self._data.move_to_end(key)
            return hit[1]
        value = await self._flight.run(f"{key}@{generation}", factory)
        self._data[key] = (generation, value)
        self._data.move_to_end(key)
        while len(self._data) > self.max_entries:
            self._data.popitem(last=False)
        return value

    def __len__(self) -> int:
        return len(self._data)

    @property
    def downloads(self) -> int:
        return self._flight.calls


_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class RawArchive:
    """Raw source responses on disk: <root>/<authority>/<election id>/<retrieved>-<sha12>.bin plus a .json sidecar. Bounded per source by file count; no personal data."""

    def __init__(self, root: Path | str, max_files_per_source: int = 200, max_bytes_per_file: int = 50 * 1024 * 1024):
        self.root = Path(root)
        self.max_files = max_files_per_source
        self.max_bytes = max_bytes_per_file

    def save(self, authority: str, election_id: str, payload: bytes, *, source_url: str, retrieved_utc: datetime | None = None, meta: dict | None = None) -> Path:
        if len(payload) > self.max_bytes:
            raise ValueError(f"response of {len(payload)} bytes exceeds the {self.max_bytes}-byte archive limit")
        retrieved = (retrieved_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        digest = hashlib.sha256(payload).hexdigest()
        directory = self.root / _SAFE.sub("_", authority) / _SAFE.sub("_", election_id)
        directory.mkdir(parents=True, exist_ok=True)
        stem = f"{retrieved.strftime('%Y%m%dT%H%M%S%f')}-{digest[:12]}"
        path = directory / f"{stem}.bin"
        tmp = directory / f".{stem}.tmp"
        tmp.write_bytes(payload)
        os.replace(tmp, path)
        sidecar = {"source_url": source_url, "retrieved_utc": retrieved.isoformat(), "sha256": digest, "bytes": len(payload), **(meta or {})}
        (directory / f"{stem}.json").write_text(json.dumps(sidecar), encoding="utf-8")
        self._prune(directory)
        return path

    def _prune(self, directory: Path) -> None:
        files = sorted(directory.glob("*.bin"))
        for old in files[: max(0, len(files) - self.max_files)]:
            old.unlink(missing_ok=True)
            old.with_suffix(".json").unlink(missing_ok=True)

    @staticmethod
    def replay(path: Path | str) -> tuple[bytes, dict]:
        """The stored payload and its metadata, verified against the recorded hash."""
        path = Path(path)
        payload = path.read_bytes()
        sidecar = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        if hashlib.sha256(payload).hexdigest() != sidecar["sha256"]:
            raise ValueError(f"archived response {path.name} no longer matches its recorded hash")
        return payload, sidecar

