"""Read-only navigation interpretation and optional bounded local speech."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import logging
import ipaddress
import threading
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import metternich, metternich_speech, metternich_online_voice, metternich_account, metternich_chat, remote_guard, security
from app.services import metternich_voice_profile as voice_profile

def require_enabled():
    from app.services.features import metternich_enabled
    if not metternich_enabled():
        raise HTTPException(404, "Not found")


router = APIRouter(prefix="/api/metternich", tags=["Metternich"], dependencies=[Depends(require_enabled)])
_buckets = OrderedDict()
_lock = threading.Lock()
_speech_slots = asyncio.Semaphore(1)


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=1800)


class Command(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    year: int = Field(default=2026, ge=2000, le=2099)
    state_fips: str | None = Field(default=None, pattern=r"^(?:\d{2}|[A-Z]\d)$")
    office_type: str | None = Field(default=None, max_length=50)
    race_id: int | None = Field(default=None, gt=0)
    country_iso3: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    history: list[Turn] = Field(default_factory=list, max_length=6)


class Account(BaseModel):
    api_key: SecretStr


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=600)


def _guard(request):
    if not remote_guard.origin_allowed(request.headers.get("origin"), request.headers.get("host")):
        raise HTTPException(403, "Cross-site assistant requests are not allowed")
    key = security.client_ip(request.scope)          # the visitor's own address, also behind the hosting proxy (where every connection shares one peer)
    with _lock:
        now = time.monotonic()
        tokens, last = _buckets.pop(key, (12.0, now))
        tokens = min(12.0, tokens + (now - last) * 2.0)
        _buckets[key] = (max(0.0, tokens - 1), now)
        while len(_buckets) > 4096:
            _buckets.popitem(last=False)
        if tokens < 1:
            raise HTTPException(429, "Please wait a moment before the next command", headers={"Retry-After": "2"})


@router.get("/capabilities")
def capabilities():
    return dict(
        name="Metternich",
        mode="navigation-and-questions",
        local_voice=metternich_speech.available(),
        speech_available=metternich_online_voice.enabled() or metternich_speech.available(),
        online_voice=metternich_online_voice.enabled(),
        voice=voice_profile.ONLINE_LABEL if metternich_online_voice.enabled() else voice_profile.LOCAL_LABEL if metternich_speech.engine().startswith("kokoro") else "British English male — Northern English (legacy fallback)",
        voice_locale=voice_profile.LOCALE,
        chat=metternich_account.status(),
        help=metternich.HELP,
        microphone="Opt-in browser recognition; browser/device support varies. The browser may use its speech service.",
    )


@router.post("/command")
def command(body: Command, request: Request, db: Session = Depends(get_db)):
    _guard(request)
    history = [turn.model_dump() for turn in body.history]
    if metternich_chat.is_question(body.text, history):
        if not chat_allowed(request):
            # The owner's paid AI account answers the owner; visitors get it only when the owner opts in (METTERNICH_PUBLIC_CHAT=1; the daily cap still applies).
            return {**metternich.reply("I can open maps, races and polls here. Open-ended questions are not available on this site."), "kind": "answer", "sources": []}
        return metternich_chat.answer(body.text, db, history=history, year=body.year, state_fips=body.state_fips, office_type=body.office_type, race_id=body.race_id, country_iso3=body.country_iso3)
    result = metternich.resolve(body.text, db, year=body.year, state_fips=body.state_fips, office_type=body.office_type, race_id=body.race_id, country_iso3=body.country_iso3)
    return result


def chat_allowed(request: Request) -> bool:
    """Open-ended questions are answered with the owner's paid AI account: for the owner's own computer and network always, and for visitors (a public
    site, or a desktop launch reached through a tunnel or forwarded port) only when the owner sets METTERNICH_PUBLIC_CHAT=1."""
    return security.is_trusted(request.scope) or security.env_flag("METTERNICH_PUBLIC_CHAT", False)


def speech_allowed(request: Request) -> bool:
    """Generating speech for arbitrary text is processor time (or a paid voice service): same rule, METTERNICH_PUBLIC_SPEECH=1 opts visitors in."""
    return security.is_trusted(request.scope) or security.env_flag("METTERNICH_PUBLIC_SPEECH", False)


def _local_owner(request: Request):
    # This computer, reached directly on its own address: never a public deployment, and never a request relayed by a proxy or tunnel (through one, every
    # visitor's connection would come from the loopback address and a forged "Host: localhost" would otherwise pass).
    if security.public_mode() or not security.is_owner_local(request.scope):
        return False
    try:
        return bool(request.client and ipaddress.ip_address(request.client.host).is_loopback and request.url.hostname in ("localhost", "127.0.0.1", "::1"))
    except ValueError:
        return False


@router.get("/account")
def account_status(request: Request):
    state = metternich_account.status()
    return {**state, "can_configure": _local_owner(request) and state["key_source"] != "environment"}


def _owner_guard(request):
    _guard(request)
    if not _local_owner(request):
        raise HTTPException(403, "Configure the API account on the laptop using http://localhost:8000.")
    if metternich_account.status()["key_source"] == "environment":
        raise HTTPException(409, "This key is configured in the server environment; update it there.")


@router.post("/account")
def connect_account(body: Account, request: Request):
    _owner_guard(request)
    try:
        return metternich_account.save(body.api_key.get_secret_value().strip())
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete("/account")
def disconnect_account(request: Request):
    _owner_guard(request)
    return metternich_account.forget()


@router.post("/speech")
async def speech(body: Speech, request: Request):
    _guard(request)
    if not metternich_online_voice.enabled() and not metternich_speech.available():
        raise HTTPException(503, "Speech is not installed")
    if metternich_online_voice.enabled():
        prepared = await asyncio.to_thread(metternich_online_voice._prepared, body.text)
        if prepared:
            return Response(prepared, media_type="audio/mpeg", headers={"Cache-Control":"no-store", "X-Metternich-Voice":voice_profile.ONLINE_ID})
    if not speech_allowed(request) and body.text not in metternich_speech.PREPARED_PHRASES:
        # Visitors hear only the prepared replies: generating speech for arbitrary text is processor time any visitor could demand.
        raise HTTPException(503, "Speech for this reply is not available on this site")
    # Refuse a queue of expensive inference jobs rather than delaying results.
    if _speech_slots.locked():
        raise HTTPException(429, "The voice is speaking; please retry shortly")
    async with _speech_slots:
        if metternich_online_voice.enabled():
            try:
                data = await asyncio.to_thread(metternich_online_voice.synthesize, body.text)
                return Response(data, media_type="audio/mpeg", headers={"Cache-Control":"no-store", "X-Metternich-Voice":voice_profile.ONLINE_ID})
            except Exception as exc:
                logging.getLogger(__name__).warning("Metternich online voice unavailable; using local speech: %s", type(exc).__name__)
        try:
            data = await asyncio.to_thread(metternich_speech.synthesize, body.text)
        except Exception as exc:
            logging.getLogger(__name__).warning("Metternich speech failed: %s", type(exc).__name__)
            raise HTTPException(503, "Local speech is unavailable") from exc
    return Response(data, media_type="audio/wav", headers={"Cache-Control": "no-store", "X-Metternich-Voice":metternich_speech.engine()})
