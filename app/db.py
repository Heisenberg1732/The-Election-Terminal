"""Database engine/session setup.

Defaults to local SQLite (per CLAUDE.md: "PostgreSQL (or SQLite for local dev)").
Set DATABASE_URL to point at Postgres in non-local environments.
"""
import os
import time
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(exist_ok=True)

DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{DATA_DIR / 'election.db'}")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db(max_attempts: int = 8, retry_delay_seconds: float = 3.0) -> None:
    """Creates any missing tables — retries on connection failure instead of
    raising on the first attempt.

    This app is normally started via a desktop shortcut (start_server.bat)
    right when the user wants it, including straight after a fresh Windows
    boot. In that window the network stack / DNS resolver isn't always
    fully up the instant this runs (a well-known race, especially over
    Wi-Fi) — a DB connection failure here previously crashed the whole
    FastAPI app during startup, before it could even begin listening, which
    is indistinguishable from "the shortcut doesn't work" to whoever just
    double-clicked it. Retrying gives a transient failure a real chance to
    clear (up to max_attempts * retry_delay_seconds ≈ 24s) before this
    actually gives up and lets the exception surface.
    """
    from app.models import election  # noqa: F401  (registers models on Base)

    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            Base.metadata.create_all(bind=engine)
            return
        except Exception as exc:
            last_error = exc
            if attempt < max_attempts:
                print(
                    f"init_db: database connection attempt {attempt}/{max_attempts} "
                    f"failed ({exc.__class__.__name__}: {exc}); retrying in {retry_delay_seconds}s..."
                )
                time.sleep(retry_delay_seconds)
    raise RuntimeError(
        f"init_db: could not connect to the database after {max_attempts} attempts"
    ) from last_error
