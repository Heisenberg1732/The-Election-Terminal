"""Keep large feed JSON decoding outside the web server's interpreter lock.

Only our local worker's output is unpickled. Remote bytes are always parsed
as JSON by that worker; they are never treated as a Python serialization.
Small responses retain HTTPX's original decoder. No result cache is added.
"""
from __future__ import annotations

import atexit
import json
from pathlib import Path
import pickle
import struct
import subprocess
import sys
import threading

FRAME = struct.Struct('!I')
PROCESS_THRESHOLD = 512 * 1024


def _read(stream, length):
    chunks = []
    while length:
        part = stream.read(length)
        if not part:
            raise EOFError('JSON decoder closed')
        chunks.append(part)
        length -= len(part)
    return b''.join(chunks)


class FeedDecoder:
    def __init__(self):
        self.process = None
        self.lock = threading.Lock()

    def _start(self):
        if self.process is None or self.process.poll() is not None:
            self.process = subprocess.Popen(
                [sys.executable, '-B', '-m', 'app.services.feed_decoder'],
                cwd=Path(__file__).resolve().parents[2],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        return self.process

    def decode(self, body):
        with self.lock:
            for attempt in range(2):
                process = self._start()
                try:
                    process.stdin.write(FRAME.pack(len(body)))
                    process.stdin.write(body)
                    process.stdin.flush()
                    length = FRAME.unpack(_read(process.stdout, FRAME.size))[0]
                    if length > 512 * 1024 * 1024:
                        raise ValueError('Oversized decoded feed')
                    # This pipe is owned by our hard-coded local subprocess.
                    # The child creates the serialization from JSON primitives.
                    ok, value = pickle.loads(_read(process.stdout, length))
                    if not ok:
                        raise ValueError('Invalid JSON feed: ' + value)
                    return value
                except (OSError, EOFError):
                    self._stop()
                    if attempt:
                        raise ValueError('JSON decoder unavailable') from None

    def _stop(self):
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=2)
        process.stdout.close()

    def close(self):
        with self.lock:
            self._stop()


_decoder = FeedDecoder()
atexit.register(_decoder.close)


def decode_response(response):
    """Called from the existing worker thread; preserve numbers/encodings."""
    return (_decoder.decode(response.content) if len(response.content) >= PROCESS_THRESHOLD
            else response.json())


def decode_json_bytes(body):
    """The same isolation for JSON embedded in an already-decoded HTML feed."""
    return _decoder.decode(body) if len(body) >= PROCESS_THRESHOLD else json.loads(body)


def _worker():
    while True:
        header = sys.stdin.buffer.read(FRAME.size)
        if not header:
            return  # parent shutdown closes the pipe; no orphan collector
        if len(header) != FRAME.size:
            return
        body = _read(sys.stdin.buffer, FRAME.unpack(header)[0])
        try:
            result = (True, json.loads(body))
        except (ValueError, RecursionError) as error:
            result = (False, type(error).__name__)
        packet = pickle.dumps(result, protocol=pickle.HIGHEST_PROTOCOL)
        sys.stdout.buffer.write(FRAME.pack(len(packet)))
        sys.stdout.buffer.write(packet)
        sys.stdout.buffer.flush()
        del body, result, packet


if __name__ == '__main__':
    try:
        _worker()
    except (BrokenPipeError, EOFError):
        pass
