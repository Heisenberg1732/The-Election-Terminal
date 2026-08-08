"""FastAPI app entrypoint.

Run with: uvicorn app.main:app --reload
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api import routes_live, routes_map, routes_ticker
from app.db import SessionLocal, init_db
from app.services.boot_check import maybe_trigger_boot_check
from app.services.live_updater import run_forever
from app.services.results_provider import get_results_provider

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if maybe_trigger_boot_check():
        print("Boot check triggered in the background — see scripts/logs/boot_check_*.log")
    provider = get_results_provider()
    task = asyncio.create_task(run_forever(SessionLocal, provider, routes_live.manager.broadcast))
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="2026 Midterms Interactive Election Map", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
app.include_router(routes_map.router)
app.include_router(routes_live.router)
app.include_router(routes_ticker.router)
