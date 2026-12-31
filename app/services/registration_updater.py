"""Keeps the data maps on the newest published figures: each state's voter-registration report, and the Census demographics.

The Voter Registration Map (and what reads the same figures: 3D heights, Margin Maps) follows each state's newest report.

Every state with a reader (app/services/registration_readers.py) is checked about once a day, and again as soon as a new
year begins in the Eastern time zone (owner, 31 December 2026: "as soon as it hits January 1st, 2027"). A report
replaces what is held only if it is newer and passes every check here; a figure keeps the date its own report gives it,
so nothing older is ever shown as the new year's. data/registration_status.json says what each state's last check did.
The Demographic Maps' 5-year American Community Survey is loaded when the Census Bureau publishes a newer one.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from sqlalchemy.orm import Session

from app.models.election import County, CountyEthnicity, CountyVoterRegistration, State
from app.services.registration_readers import HEADERS, READERS, Report
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

STATUS_PATH = Path(__file__).resolve().parents[2] / "data" / "registration_status.json"
EASTERN = ZoneInfo("America/New_York")
CHECK_EVERY = timedelta(hours=20)
NAME_ALIASES = {"BALTIMORE CO.": "Baltimore", "PR. GEORGE'S": "Prince George's"}


def name_key(name: str) -> str:
    name = NAME_ALIASES.get(name, name).replace("&", " and ")
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\b(saint|st)\b", "st", text)
    text = re.sub(r"\b(county|parish)\b", "", text)
    return re.sub(r"[^a-z0-9]", "", text)


def due(last_checked: str | None, now: datetime) -> bool:
    if not last_checked:
        return True
    last = datetime.fromisoformat(last_checked)
    new_year = datetime(now.astimezone(EASTERN).year, 1, 1, tzinfo=EASTERN)
    return now - last >= CHECK_EVERY or last < new_year <= now


def apply_report(db: Session, abbr: str, report: Report, today: date) -> str:
    """Stores a report that is newer than what is held and believable; says what happened either way."""
    held = (db.query(County.name, CountyVoterRegistration)
            .join(CountyVoterRegistration, CountyVoterRegistration.county_fips == County.fips)
            .join(State, State.fips == County.state_fips).filter(State.abbr == abbr).all())
    if not held:
        return "rejected: nothing held for this state to compare with"
    newest = max(reg.as_of_date for _, reg in held)
    if report.as_of <= newest:
        return f"unchanged: the newest report found is dated {report.as_of}, {newest} is held"
    if report.as_of > today:
        return f"rejected: dated in the future ({report.as_of})"
    old = {name_key(name): reg for name, reg in held}
    new = {name_key(name): values for name, values in report.rows.items() if "total" not in name.lower()}
    if set(old) != set(new):
        return f"rejected: counties differ (missing {sorted(set(old) - set(new))[:5]}, unknown {sorted(set(new) - set(old))[:5]})"
    for key, (total, dem, rep) in new.items():
        reg = old[key]
        if total <= 0 or (dem or 0) + (rep or 0) > total:
            return f"rejected: impossible figures for {key}"
        if reg.dem_registered_voters is not None and not (dem and rep):
            return f"rejected: no party split for {key}, which is held with one"
        low, high = (0.75, 1.3) if reg.registered_voters >= 5000 else (0.6, 1.6)
        if not low <= total / reg.registered_voters <= high:
            return f"rejected: {key} moved from {reg.registered_voters} to {total}"
    before, after = sum(r.registered_voters for r in old.values()), sum(v[0] for v in new.values())
    if not 0.85 <= after / before <= 1.15:
        return f"rejected: statewide total moved from {before} to {after}"
    for key, (total, dem, rep) in new.items():
        reg = old[key]
        reg.registered_voters, reg.dem_registered_voters, reg.rep_registered_voters = total, dem, rep
        reg.as_of_date, reg.source_url = report.as_of, report.url
        reg.notes = f"{report.basis} Read automatically {today.isoformat()}."
    db.commit()
    return f"updated: {len(new)} areas, {after:,} registered as of {report.as_of} (was {before:,} as of {newest})"


def _read_status() -> dict:
    try:
        return json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


ROOT = Path(__file__).resolve().parents[2]
ACS_GEOS = "https://www2.census.gov/programs-surveys/acs/summary_file/{year}/table-based-SF/documentation/Geos{year}5YR.txt"


def newer_demographics(held_year: int) -> bool:
    try:
        return requests.head(ACS_GEOS.format(year=held_year + 1), headers=HEADERS, timeout=(10, 30)).status_code == 200
    except requests.RequestException:
        return False


def load_demographics(year: int) -> None:
    """In a process of its own: the loader reads several national files and must not hold up the website."""
    subprocess.run([sys.executable, "-m", "ingestion.load_census_demographics", "--vintage", str(year)],
                   cwd=ROOT, check=True, timeout=3 * 3600, capture_output=True)


def check_demographics(session_factory, now: datetime, status: dict) -> None:
    entry = status.get("demographics", {})
    if not due(entry.get("checkedAt"), now):
        return
    db = session_factory()
    try:
        labels = [row[0] for row in db.query(CountyEthnicity.vintage).distinct()]
    finally:
        db.close()
    years = [int(label[-4:]) for label in labels if label and label[-4:].isdigit()]
    if not years:
        return
    held = max(years)
    try:
        if newer_demographics(held):
            load_demographics(held + 1)
            result = f"loaded the {held - 3}-{held + 1} survey"
        else:
            result = f"the {held - 4}-{held} survey is the newest published"
    except (OSError, subprocess.SubprocessError) as error:
        logger.exception("demographics refresh failed")
        result = f"failed: {type(error).__name__}"
    status["demographics"] = {"checkedAt": now.isoformat(), "result": result}
    atomic_write_json(STATUS_PATH, status)


def run_pass(session_factory, now: datetime | None = None, readers=None) -> dict:
    """Checks every state that is due. One state failing never stops the others."""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(EASTERN).date()
    status = _read_status()
    for abbr, reader in sorted((readers or READERS).items()):
        entry = status.get(abbr, {})
        if not due(entry.get("checkedAt"), now):
            continue
        db = session_factory()
        try:
            report = reader(today)
            result = apply_report(db, abbr, report, today) if report else "no report found"
        except Exception as error:                                    # a changed layout must not stop the other states
            db.rollback()
            logger.exception("registration refresh failed for %s", abbr)
            result = f"failed: {type(error).__name__}: {str(error)[:150]}"
        finally:
            db.close()
        status[abbr] = {"checkedAt": now.isoformat(), "result": result}
        atomic_write_json(STATUS_PATH, status)
    if readers is None:
        check_demographics(session_factory, now, status)
    return status
