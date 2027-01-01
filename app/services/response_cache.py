"""The maps' own data answers, kept for a moment.

Most visitors ask for the same few things (the national map, a state's counties), and between two changes of the database the answer is the same. Each is kept as it left
the server, already compressed, and handed back until one of three things happens:

  * anything is committed to the database -- by this server or by a loader run beside it (SQLite's `data_version`). An answer is never older than the data, so a page
    that reloads because a result was pushed to it always gets that result;
  * MAX_AGE_SECONDS pass -- a race turns "live" when its polls close, with nothing written to the database, and a few answers also read data files;
  * the memory limit is reached (the least recently used goes first).

A browser that already holds the same answer is told so (ETag / 304) and downloads nothing. Only the addresses in CACHEABLE_PATH_RE are kept: data that depends on
nothing but the address, the election year and what is in the database. It is off until the server has started (enable()), and off whenever a test has put its own
database in place, so a test never sees another's answer.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import sqlite3
import threading
import time
from collections import OrderedDict

MAX_AGE_SECONDS = 15.0
MAX_ENTRY_BYTES = 12 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024

CACHEABLE_PATH_RE = re.compile(
    r"^/api/(?:states\.geojson|states/statuses\.json|state-legislative/(?:control|states)|world/poll-closes|certification|us/chamber-call-counts/[A-Z_]+"
    r"|swing/[0-9A-Z]{2}/(?:trend|races)"
    r"|state/[0-9A-Z]{2}/(?:races|counties\.geojson|municipalities\.geojson|demographics\.geojson|demographic-breakdown|voter-registration\.geojson"
    r"|districts\.geojson|districts/(?:geometry\.geojson|statuses\.json)|legislature/[a-z_]+/(?:geometry\.geojson|statuses\.json|districts\.geojson|call-counts)))$")


class DataStamp:
    """A number that changes whenever anything is committed to the SQLite database. The connection it is read on never writes, so every commit counts, our own
    included. None when it cannot be read (not SQLite, or the file is locked): then nothing is served from memory."""

    def __init__(self, path: str | None):
        self._path, self._connection, self._lock = path, None, threading.Lock()

    def read(self) -> int | None:
        if not self._path:
            return None
        with self._lock:
            try:
                if self._connection is None:
                    self._connection = sqlite3.connect(f"file:{self._path}?mode=ro", uri=True, check_same_thread=False, timeout=0.05)
                return self._connection.execute("PRAGMA data_version").fetchone()[0]
            except sqlite3.Error:
                return None

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None


class _Entry:
    __slots__ = ("stamp", "at", "headers", "body", "etag")

    def __init__(self, stamp, at, headers, body, etag):
        self.stamp, self.at, self.headers, self.body, self.etag = stamp, at, headers, body, etag


class ResponseCache:
    def __init__(self, *, max_age: float = MAX_AGE_SECONDS, max_total: int = MAX_TOTAL_BYTES, now=time.monotonic):
        self.max_age, self.max_total, self._now = max_age, max_total, now
        self.stamp = DataStamp(None)
        self.enabled = False
        self._entries: OrderedDict[tuple, _Entry] = OrderedDict()
        self._size = 0
        self._locks: dict[tuple, asyncio.Lock] = {}

    def enable(self, database_path: str | None) -> None:
        self.disable()
        self.stamp = DataStamp(database_path)
        self.enabled = bool(database_path)

    def disable(self) -> None:
        self.enabled = False
        self.stamp.close()
        self.clear()

    def clear(self) -> None:
        self._entries.clear()
        self._locks.clear()
        self._size = 0

    def get(self, key: tuple, stamp: int) -> _Entry | None:
        entry = self._entries.get(key)
        if entry is None or entry.stamp != stamp or self._now() - entry.at >= self.max_age:
            return None
        self._entries.move_to_end(key)
        return entry

    def put(self, key: tuple, entry: _Entry) -> None:
        old = self._entries.pop(key, None)
        if old is not None:
            self._size -= len(old.body)
        if len(entry.body) > MAX_ENTRY_BYTES:
            return
        self._entries[key] = entry
        self._size += len(entry.body)
        while self._size > self.max_total and self._entries:
            self._size -= len(self._entries.popitem(last=False)[1].body)

    def lock(self, key: tuple) -> asyncio.Lock:
        if len(self._locks) > 4_000:
            self._locks = {k: v for k, v in self._locks.items() if v.locked()}
        return self._locks.setdefault(key, asyncio.Lock())

    def entry(self, stamp: int, headers: list, body: bytes) -> _Entry:
        etag = b'W/"' + hashlib.sha1(body).hexdigest()[:20].encode("ascii") + b'"'
        names = {name.lower() for name, _ in headers}
        headers = [(name, value) for name, value in headers if name.lower() not in (b"content-length", b"vary")]
        if b"etag" in names:
            etag = next(value for name, value in headers if name.lower() == b"etag")
        else:
            headers.append((b"etag", etag))
        if b"cache-control" not in names:
            headers.append((b"cache-control", b"no-cache"))
        # The same address answers for every election year (a request header), so a browser must keep them apart.
        headers.append((b"vary", b"Accept-Encoding, X-Election-Year"))
        return _Entry(stamp, self._now(), headers, body, etag)


cache = ResponseCache()


def _header(scope, name: bytes) -> bytes:
    return next((value for key, value in scope.get("headers") or () if key == name), b"")


def _same_tag(sent: bytes, held: bytes) -> bool:
    plain = held.removeprefix(b"W/")
    return any(tag.strip().removeprefix(b"W/") == plain for tag in sent.split(b",")) if sent else False


class ResponseCacheMiddleware:
    """Sits just outside compression, so what is kept is what is sent."""

    def __init__(self, app, store: ResponseCache = cache):
        self.app, self.store = app, store

    async def __call__(self, scope, receive, send):
        store = self.store
        if (not store.enabled or scope["type"] != "http" or scope.get("method") != "GET" or not CACHEABLE_PATH_RE.match(scope.get("path", ""))
                or getattr(scope.get("app"), "dependency_overrides", None)):
            await self.app(scope, receive, send)
            return
        stamp = store.stamp.read()          # read before the answer is made: a commit during it makes the kept copy out of date at once
        if stamp is None:
            await self.app(scope, receive, send)
            return
        gzipped = b"gzip" in _header(scope, b"accept-encoding")
        key = (scope["path"], scope.get("query_string", b""), _header(scope, b"x-election-year"), gzipped)
        entry = store.get(key, stamp)
        if entry is None:
            async with store.lock(key):     # many visitors asking at once make the answer once
                entry = store.get(key, stamp)
                if entry is None:
                    entry = await self._make(scope, receive, send, key, stamp)
                    if entry is None:       # not an answer to keep: it has already been sent
                        return
        if _same_tag(_header(scope, b"if-none-match"), entry.etag):
            kept = [(name, value) for name, value in entry.headers if name.lower() in (b"etag", b"cache-control", b"vary")]
            await send({"type": "http.response.start", "status": 304, "headers": kept})
            await send({"type": "http.response.body", "body": b""})
            return
        await send({"type": "http.response.start", "status": 200, "headers": entry.headers + [(b"content-length", str(len(entry.body)).encode("ascii"))]})
        await send({"type": "http.response.body", "body": entry.body})

    async def _make(self, scope, receive, send, key, stamp):
        messages: list[dict] = []

        async def collect(message):
            messages.append(message)

        # The inner layers must answer in full: a validator the browser sent is judged here, against the finished answer.
        inner = {**scope, "headers": [(k, v) for k, v in scope.get("headers") or () if k != b"if-none-match"]}
        await self.app(inner, receive, collect)
        start = next((m for m in messages if m["type"] == "http.response.start"), None)
        headers = list(start.get("headers") or ()) if start else []
        if start is None or start["status"] != 200 or any(name.lower() == b"set-cookie" for name, _ in headers):
            for message in messages:
                await send(message)
            return None
        entry = self.store.entry(stamp, headers, b"".join(m.get("body") or b"" for m in messages if m["type"] == "http.response.body"))
        self.store.put(key, entry)
        return entry
