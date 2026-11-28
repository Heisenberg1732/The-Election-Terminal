"""Database engine/session setup.

Defaults to local SQLite (per CLAUDE.md: "PostgreSQL (or SQLite for local dev)").
Set DATABASE_URL to point at Postgres in non-local environments.
"""
import os
import time
from pathlib import Path

from datetime import date

from fastapi import HTTPException, Request
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker, with_loader_criteria

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(exist_ok=True)

DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{DATA_DIR / 'election.db'}")

# timeout: SQLite's own busy-wait window (seconds) before a write raises
# "database is locked", rather than failing instantly -- this app now has
# more than one background writer that can legitimately overlap (the live
# poller in live_updater.py, plus a startup catch-up sweep in
# app/main.py's lifespan, each opening their own session on their own
# thread), and SQLite's default (no wait at all) turns any real overlap
# into a hard crash instead of one writer briefly waiting its turn.
connect_args = {"check_same_thread": False, "timeout": 30.0} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


@event.listens_for(Session, "before_flush")
def _protect_public_use_us_portraits(session, flush_context, instances) -> None:
    from app.services.us_portrait_policy import enforce_pending

    enforce_pending(session)


# ELECTION YEAR SCOPING. Races carry their own election_date, and the 2026 map's code (national summaries, state race lists, tickers, live updating) has
# always assumed every Race row in the database belongs to the 2026 cycle. The 2027 elections (the U.S. governorships of Kentucky, Louisiana and Mississippi)
# live in the same tables, so every ORM query is scoped to ONE year's races: 2026-and-earlier by default, or 2027 when the session was opened for a request
# that carries "X-Election-Year: 2027" (the 2027 U.S. map's own fetches). A 2027 race therefore never reaches a 2026 view, and vice versa.
DEFAULT_ELECTION_YEAR = 2026
YEAR_SCOPED_FROM = date(2027, 1, 1)


def _race_year_bounds(year: int) -> tuple[date | None, date]:
    """(inclusive lower bound or None, exclusive upper bound) of the Race.election_date values a session for `year` sees."""
    if year >= YEAR_SCOPED_FROM.year:
        return date(year, 1, 1), date(year + 1, 1, 1)
    return None, YEAR_SCOPED_FROM


@event.listens_for(Session, "do_orm_execute")
def _scope_races_to_election_year(state) -> None:
    if not state.is_select or state.is_column_load or state.is_relationship_load:
        return
    if state.execution_options.get("all_election_years"):
        return                       # opt-in per statement (live_updater.cycle_years); never set by request handling
    from app.models.election import Race   # imported late: the models import Base from this module

    lower, upper = _race_year_bounds(state.session.info.get("election_year", DEFAULT_ELECTION_YEAR))
    criteria = (Race.election_date < upper) if lower is None else ((Race.election_date >= lower) & (Race.election_date < upper))
    state.statement = state.statement.options(with_loader_criteria(Race, criteria, include_aliases=True))


# X-Election-Year values the server accepts. Anything before 2027 falls in the default (2026-and-earlier) scope; the bound only keeps date arithmetic in range.
MIN_ELECTION_YEAR, MAX_ELECTION_YEAR = 2000, 2100


def get_db(request: Request = None):
    header = request.headers.get("x-election-year") if request is not None else None
    year = None
    if header and header.isascii() and header.isdigit():
        year = int(header)
        if not MIN_ELECTION_YEAR <= year <= MAX_ELECTION_YEAR:
            raise HTTPException(status_code=400, detail=f"X-Election-Year must be between {MIN_ELECTION_YEAR} and {MAX_ELECTION_YEAR}")
    db = SessionLocal()
    if year is not None:
        db.info["election_year"] = year
    try:
        yield db
    finally:
        db.close()


def _ensure_columns() -> None:
    """Adds any model column missing from an already-existing table.

    This app has no migration tool: init_db only ever ran create_all, which
    creates MISSING TABLES but never touches an existing one -- so a column
    added to a model (e.g. ResultSnapshot.reporting_basis, added for the
    2026 general) silently never appeared in a database created before it,
    and the first INSERT naming it would fail. Only ever ADDs nullable
    columns (never drops/alters -- SQLite can't, and nothing here should),
    so it's safe to run on every startup; a column that already exists is
    skipped. Works on SQLite and Postgres alike (plain ALTER TABLE ... ADD
    COLUMN, with the type rendered for the active dialect).
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            present = {col["name"] for col in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in present:
                    continue
                if not column.nullable and column.default is None and column.server_default is None:
                    # Would need a backfill value; never guess one here.
                    continue
                col_type = column.type.compile(dialect=engine.dialect)
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type}'))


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
    from app.models import election, polling_history  # noqa: F401  (registers models on Base)

    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            Base.metadata.create_all(bind=engine)
            _ensure_columns()
            # create_all does not add an index to an already existing table.
            # Columns must exist first; never rewrite or delete historical data.
            table = election.ResultSnapshot.__table__
            existing_indexes = None
            if engine.dialect.name == "sqlite":
                from sqlalchemy import text
                with engine.connect() as conn:
                    existing_indexes = set(conn.execute(text(
                        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='result_snapshots'"
                    )).scalars())
            for index in table.indexes:
                if index.name in {"ix_result_snapshots_authority", "ix_result_snapshots_statewide_provider"}:
                    if existing_indexes is None:
                        index.create(bind=engine, checkfirst=True)
                    elif index.name not in existing_indexes:
                        index.create(bind=engine, checkfirst=False)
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
