"""Optional free Edge neural speech; reply text only, with a bounded timeout.

This is an unofficial client for Edge's online service, not a guaranteed API.
Local speech remains available if the service or Internet connection fails.
"""
from __future__ import annotations

import asyncio
from functools import lru_cache
import importlib.util
import hashlib
import os
from pathlib import Path
import re
import threading
import time

from app.services import metternich_voice_profile as profile

VOICE = profile.ONLINE_VOICE
STYLE = profile.STYLE
RATE = profile.ONLINE_RATE
PITCH = profile.ONLINE_PITCH
PREPARED_DIR = Path(__file__).resolve().parents[2] / 'data/metternich/edge_prepared'
_failure_until = 0.0
_lock = threading.Lock()


def _prepared_path(text):
    from app.services.metternich_speech import PREPARED_PHRASES
    if text not in PREPARED_PHRASES:
        return None  # do not persist private/general questions or replies
    key = hashlib.sha256(('\0'.join((VOICE,STYLE,RATE,PITCH,text))).encode('utf-8')).hexdigest()
    return PREPARED_DIR / (key+'.mp3')


def _prepared(text):
    path = _prepared_path(text)
    try:
        if path and path.stat().st_size <= 6_000_000:
            data = path.read_bytes()
            if data.startswith(b'ID3') or len(data)>2 and data[0]==255 and data[1]&224==224:
                return data
    except OSError:
        pass
    return None


def enabled():
    return os.environ.get('METTERNICH_VOICE', 'edge').lower() != 'local' and importlib.util.find_spec('edge_tts') is not None


async def _generate(text):
    import edge_tts
    # Edge accepts ordinary text, not arbitrary phoneme/expressive SSML.
    spoken = re.sub(r'\bMetternich\b', 'Metternick', text, flags=re.I)
    output = bytearray()
    async with asyncio.timeout(8):
        request = edge_tts.Communicate(spoken, VOICE, rate=RATE, pitch=PITCH, connect_timeout=4, receive_timeout=6)
        async for packet in request.stream():
            if packet['type'] == 'audio':
                output.extend(packet['data'])
                if len(output) > 6_000_000:
                    raise ValueError('Oversized speech response')
    if not output:
        raise ValueError('Empty neural speech response')
    return bytes(output)


@lru_cache(maxsize=24)
def _cached(text, voice, style):
    data = asyncio.run(_generate(text))
    path = _prepared_path(text)
    if path:
        try:
            path.parent.mkdir(parents=True,exist_ok=True)
            temp = path.with_suffix('.tmp')
            temp.write_bytes(data)
            temp.replace(path)
        except OSError:
            pass  # a read-only installation can still speak
    return data


def synthesize(text):
    global _failure_until
    if not enabled():
        raise RuntimeError('Online voice is disabled')
    if not isinstance(text, str) or not 1 <= len(text) <= 600:
        raise ValueError('Speech requires 1–600 characters')
    prepared = _prepared(text)
    if prepared:
        return prepared
    with _lock:
        if time.monotonic() < _failure_until:
            raise RuntimeError('Online voice is temporarily unavailable')
        try:
            return _cached(text, VOICE, STYLE)
        except Exception:
            _failure_until = time.monotonic() + 60
            raise
