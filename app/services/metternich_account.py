"""Owner-local Anthropic configuration. Keys never reach capabilities or logs."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import threading

import httpx

FOLDER = Path(__file__).resolve().parents[2] / "data/metternich"
ACCOUNT_FILE = FOLDER / "anthropic_account.json"
MODEL = "claude-haiku-4-5-20251001"
API = "https://api.anthropic.com/v1"
_lock = threading.Lock()


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def protect(data: bytes, *, decrypt=False) -> bytes:
    if os.name != "nt":
        raise RuntimeError("Use ANTHROPIC_API_KEY on this operating system")

    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = _Blob()
    function = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise RuntimeError("Windows could not protect the API key")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(ctypes.cast(target.data, ctypes.c_void_p))


def credentials() -> tuple[str | None, str]:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if key:
        return key, os.environ.get("ANTHROPIC_MODEL", MODEL)
    try:
        saved = json.loads(ACCOUNT_FILE.read_text(encoding="utf-8"))
        return protect(base64.b64decode(saved["encrypted_key"], validate=True), decrypt=True).decode("utf-8"), MODEL
    except (OSError, ValueError, KeyError, RuntimeError):
        return None, MODEL


def status():
    key, model = credentials()
    return dict(configured=bool(key), provider="Anthropic", model=model, key_source="environment" if os.environ.get("ANTHROPIC_API_KEY") else "local", daily_question_limit=100)


def save(key: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,256}", key):
        raise ValueError("Enter a valid Anthropic API key; it has not been saved.")
    try:
        response = httpx.get(API + "/models", params={"limit": 100}, headers={"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=12)
    except httpx.HTTPError:
        raise ValueError("Could not contact Anthropic. The key has not been saved.") from None
    if response.status_code != 200:
        raise ValueError("Anthropic could not validate this key. Check the key and API account permissions.")
    if not any(item.get("id") == MODEL for item in response.json().get("data", [])):
        raise ValueError("This account does not list Claude Haiku 4.5. The key has not been saved.")
    encrypted = protect(key.encode("utf-8"))
    with _lock:
        FOLDER.mkdir(parents=True, exist_ok=True)
        temp = ACCOUNT_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps({"provider": "Anthropic", "encrypted_key": base64.b64encode(encrypted).decode("ascii")}), encoding="utf-8")
        temp.replace(ACCOUNT_FILE)
    return status()


def forget():
    with _lock:
        ACCOUNT_FILE.unlink(missing_ok=True)
    return status()
