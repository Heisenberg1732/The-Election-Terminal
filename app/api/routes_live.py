"""WebSocket endpoint that pushes live race updates to connected clients."""
from __future__ import annotations

import asyncio
import json
import re
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect

from app.api import live_send

logger = logging.getLogger(__name__)
router = APIRouter()


class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, message: dict):
        # Snapshot BEFORE any await (B08: a concurrent connect/disconnect must not change which sockets this call visits), then send to all of them concurrently
        # with one deadline each (app/api/live_send.py), so a client that stopped reading cannot delay the others or the poller that awaits this.
        from app.services import security

        # Live updates carry names from results feeds; like every JSON answer, they leave without HTML tags (SECURITY_AUDIT.md).
        dead = await live_send.send_to_all(list(self.active), security.neutralize_markup(message))
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()
MAX_CLIENT_MESSAGE_CHARS = 2048


def require_ops_access(request: Request) -> None:
    """The /api/ops/* health endpoints describe the server's inner workings (jobs, sources, errors). They answer the owner's own computer and network, or
    a request carrying OPS_TOKEN in an X-Ops-Token header; to anyone else they do not exist (SECURITY_AUDIT.md)."""
    from app.services import security

    if not security.ops_access_allowed(request.scope):
        raise HTTPException(status_code=404, detail="Not Found")


def israel_relay_origin(request: Request) -> str | None:
    from app.services import security
    from ingestion import israel_cec_relay as relay

    # This computer only, reached directly: never on a public website, and never through a proxy or tunnel (where every visitor would appear to be local).
    if security.public_mode() or not security.is_owner_local(request.scope):
        raise HTTPException(status_code=403, detail="this endpoint accepts captures from the local computer only")
    origin = request.headers.get("origin")
    # An official page's origin, or the browser extension the person installed themselves (tools/israel_cec_bridge_extension): a web page cannot send a chrome-extension:// origin, and the file is still
    # validated (current election, official address, real counts) before anything is published.
    extension = bool(origin and re.fullmatch(r"chrome-extension://[a-p]{32}", origin))
    if origin is not None and not extension and not relay.host_allowed(origin):
        raise HTTPException(status_code=403, detail="captures must originate on an official election/government page")
    return origin


@router.options("/api/israel/relay", status_code=204)
async def israel_cec_relay_options(request: Request):
    origin = israel_relay_origin(request)
    if not origin or request.headers.get("access-control-request-method", "").upper() != "POST":
        raise HTTPException(status_code=403, detail="only official-page POST requests are allowed")
    requested = {h.strip().lower() for h in request.headers.get("access-control-request-headers", "").split(",") if h.strip()}
    if requested - {"content-type"}:
        raise HTTPException(status_code=403, detail="unsupported capture request headers")
    headers = {"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "POST", "Access-Control-Allow-Headers": "Content-Type", "Vary": "Origin"}
    if request.headers.get("access-control-request-private-network") == "true":
        headers["Access-Control-Allow-Private-Network"] = "true"
    return Response(status_code=204, headers=headers)


@router.post("/api/israel/relay", status_code=204)
async def israel_cec_relay(request: Request):
    """Stores one response the person's OWN browser received from the Israeli Central Elections Committee's results pages (see ingestion/israel_cec_relay.py and scripts/israel_cec_relay_snippet.js), for a
    machine that cannot reach the CEC itself. Accepted from this computer only (the server also listens for a tablet on the network, which must not be able to write here); size-limited; only bechirot.gov.il /
    data.gov.il addresses are kept. Valid CSV captures wake the existing updater;
    all election-result publication still goes through its validated builder."""
    from ingestion import israel_cec_relay as relay

    origin = israel_relay_origin(request)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > relay.MAX_BODY_BYTES + 4096:
        raise HTTPException(status_code=413, detail="capture too large")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > relay.MAX_BODY_BYTES + 4096:
            raise HTTPException(status_code=413, detail="capture too large")
    try:
        entry = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="not JSON") from None
    if not isinstance(entry, dict):
        raise HTTPException(status_code=400, detail="not an object")
    try:
        digest = await asyncio.to_thread(relay.valid_csv_digest, entry)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    entry["captureVerified"] = True  # checked official Origin, or explicit local non-browser request
    await asyncio.to_thread(relay.store, entry)                          # a disk write must not block the event loop
    if digest:
        from app.services.israel_updater import request_refresh

        request_refresh(digest)
    return Response(status_code=204, headers={"Access-Control-Allow-Origin": origin, "Vary": "Origin"} if origin else {})


@router.get("/api/ops/live-status", dependencies=[Depends(require_ops_access)])
def live_status():
    """Per-state live-pipeline health (last fetch / last real data / last
    stored change, fetch errors, unmatched candidate names, vote-count
    regressions) -- see live_ops_metrics. In-process only: resets on restart."""
    from app.services import live_ops_metrics

    return live_ops_metrics.snapshot()


@router.get("/api/ops/upcoming-elections", dependencies=[Depends(require_ops_access)])
def upcoming_election_sources():
    """Public discovery evidence, distinct from verified live vote ingestion."""
    from app.services.upcoming_election_watch import read_status
    return read_status()


@router.get("/api/ops/jobs", dependencies=[Depends(require_ops_access)])
def job_health():
    """Background-work health: HTTP availability, failed/stale jobs, in-flight worker threads and event-loop lag, each job's last start/success/error/duration.
    A job that does not report cycles is only known to be running (see job_registry). In-process only: resets on restart."""
    from app.services.job_registry import jobs
    from app.services.polling_scheduler import scheduler

    snapshot = jobs.snapshot()
    snapshot["polling"] = scheduler.snapshot()                         # additive: per-source next check, last attempt/success/change, queue age, failures and the dataset revision
    from app.services.early_vote_collector import collector

    snapshot["early_vote"] = collector.snapshot()                      # additive: the Early Voting Map's per-source clocks, retries and health
    return snapshot


@router.get("/api/ops/profile", dependencies=[Depends(require_ops_access)])
def thread_profile(seconds: float = 10.0):
    """Which lines the program's threads are busy on, sampled for up to 30 seconds (job_registry.sample)."""
    from app.services.job_registry import jobs

    return jobs.sample(min(max(seconds, 1.0), 30.0))


@router.get("/api/ops/certified-results", dependencies=[Depends(require_ops_access)])
def certified_results_status():
    """Which states' certified totals have been stored, which races still wait and why (certified_results)."""
    from app.services import certified_results
    from app.services.certification import _read

    return _read(certified_results.STATUS_PATH)


@router.get("/api/ops/certification", dependencies=[Depends(require_ops_access)])
def certification_report():
    """Every election held: when its official results are expected, whether they are out, and what needs a person (certification.report)."""
    from app.db import SessionLocal
    from app.services import certification

    with SessionLocal() as db:
        return certification.report(db)


@router.get("/api/ops/us-general", dependencies=[Depends(require_ops_access)])
def us_general_health():
    """Pre-count validation, bounded detail queue, quarantines and retry health."""
    from app.services.us_general_results import runtime_snapshot

    return runtime_snapshot()


@router.get("/api/polls/revision")
def polling_revision():
    """The light document an open polls page checks every 30-60 seconds (static/js/polling_refresh.js): a dataset revision per polling source that advances only when the published polls really
    changed. A visit never triggers a collector request -- browsers read this, not the pollsters or Wikipedia."""
    from fastapi.responses import JSONResponse

    from app.services.polling_scheduler import scheduler

    return JSONResponse(scheduler.revisions_public(), headers={"Cache-Control": "no-cache"})


@router.get("/api/early-vote/revision")
def early_vote_revision():
    """The light document an open Early Voting Map checks (static/js/map_app.js): a revision per source that advances only when its published numbers really changed. Reads stored state only -- a
    visit never triggers a collector request."""
    from fastapi.responses import JSONResponse

    from app.services.early_vote_collector import collector

    return JSONResponse(collector.revisions_public(), headers={"Cache-Control": "no-cache"})


@router.websocket("/ws/live")
async def live_updates(ws: WebSocket):
    await manager.connect(ws)
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw) > MAX_CLIENT_MESSAGE_CHARS:
                await ws.close(code=1009)            # this channel only ever receives a tiny heartbeat; anything large is not this page talking
                return
            # The client's own heartbeat (map_app.js): answered so it can tell a live path from a silently dead one and reconnect. Anything else is ignored.
            try:
                if json.loads(raw).get("type") == "ping":
                    await ws.send_text(json.dumps({"type": "pong"}))
            except (ValueError, AttributeError):
                pass
    except WebSocketDisconnect:
        pass
    except Exception:
        # Any OTHER real failure on this socket (not a clean disconnect)
        # must still reach manager.disconnect below via `finally` --
        # same real "always clean up, not just on the one exception type
        # we expected" fix as routes_remote.remote_session (B09).
        logger.exception("Unexpected error in live_updates")
    finally:
        manager.disconnect(ws)
