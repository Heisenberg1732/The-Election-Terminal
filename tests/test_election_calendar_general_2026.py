"""Data-completeness guard for the 2026 general election (Nov 3) poll-close
calendar -- see improvements.txt's own "2026 MIDTERMS (NOV 3) - 50-STATE LIVE
RESULTS PLAN", section 4. Reads ingestion/election_calendar.csv directly (the
file the loader ingests), so a state silently dropping out of the calendar
fails CI rather than quietly reading as "upcoming" all election night.
"""
import csv
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.models.election import PollClose
from app.services import calendar_service

CSV_PATH = Path(__file__).resolve().parent.parent / "ingestion" / "election_calendar.csv"
GENERAL_DATE = "2026-11-03"
ALL_JURISDICTIONS = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC "
    "ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)
# States whose polls genuinely close on more than one clock (see the CSV's
# own per-region rows) -- each must have at least two Nov 3 region rows.
SPLIT_STATES = {"AK", "FL", "ID", "IN", "KS", "KY", "MI", "ND", "NE", "NH", "OR", "SD", "TN", "TX"}


def _general_rows():
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r["election_date"] == GENERAL_DATE]


def test_every_state_and_dc_has_a_nov_3_poll_close_row():
    present = {r["state_abbr"] for r in _general_rows()}
    assert ALL_JURISDICTIONS - present == set()


def test_split_timezone_states_have_one_row_per_region():
    by_state = {}
    for r in _general_rows():
        by_state.setdefault(r["state_abbr"], []).append(r)
    for st in SPLIT_STATES:
        regions = {(r["timezone"], r["region_label"]) for r in by_state.get(st, [])}
        assert len(regions) >= 2, f"{st} should have a Nov 3 row per timezone region"


def test_every_nov_3_row_has_a_valid_iana_timezone_and_source():
    for r in _general_rows():
        ZoneInfo(r["timezone"])  # raises for a bogus id
        assert r["source_url"].startswith("http"), f"{r['state_abbr']} row has no real source URL"
        datetime.strptime(r["local_close_time"], "%H:%M")


def test_nov_3_is_on_standard_time_in_every_zone():
    # DST ends Nov 1, 2026 -- a hardcoded UTC offset for a "summer" zone
    # would be an hour off on election night. zoneinfo handles it; this
    # just pins the real fact the plan relies on.
    for r in _general_rows():
        dt = datetime(2026, 11, 3, 12, 0, tzinfo=ZoneInfo(r["timezone"]))
        assert dt.dst().total_seconds() == 0, f"{r['state_abbr']} {r['timezone']} unexpectedly on DST on Nov 3"


def _poll_closes_for(state_abbr: str) -> list[PollClose]:
    return [
        PollClose(
            state_fips="00", election_date=date(2026, 11, 3),
            local_close_time=datetime.strptime(r["local_close_time"], "%H:%M").time(),
            timezone=r["timezone"], region_label=r["region_label"] or None,
            reports_progressively=(r["reports_progressively"] or "").lower() == "true",
        )
        for r in _general_rows() if r["state_abbr"] == state_abbr
    ]


@pytest.mark.parametrize(
    "state_abbr, first_close_et, last_close_et, progressive",
    [
        ("KY", "18:00", "19:00", True),    # east closes 6pm ET, west 6pm CT = 7pm ET; reports progressively
        ("FL", "19:00", "20:00", True),    # owner decision 2026-11-03: networks report at the majority-zone (7pm ET) close, though the Division of Elections holds statewide returns to 8pm ET
        ("ND", "20:00", "21:00", True),    # 7pm CT / 7pm MT, statutory default (NDCC 16.1-01-03); owner decision 2026-11-03: taken from the first close
        ("AK", "00:00", "01:00", True),    # next-day ET: Alaska 8pm AKST, Aleutians 8pm HAST; first votes on 3 Nov 2026 arrived at 00:42 ET, before the Aleutians closed
        ("TN", "20:00", "20:00", False),   # two clocks, one real instant
    ],
)
def test_split_state_effective_close_follows_its_progressive_flag(state_abbr, first_close_et, last_close_et, progressive):
    pcs = _poll_closes_for(state_abbr)
    regions = calendar_service.region_closes_et(date(2026, 11, 3), pcs)
    assert regions[0]["close_et"].strftime("%H:%M") == first_close_et
    assert regions[-1]["close_et"].strftime("%H:%M") == last_close_et
    effective = calendar_service.effective_poll_close_et(date(2026, 11, 3), pcs).strftime("%H:%M")
    assert effective == (first_close_et if progressive else last_close_et)
