"""Seed Office + GENERAL Race shells for every US House district.

Unlike Senate/Governor — a small, fixed set of races each cycle, individually
curated in races_candidates.csv — every one of the House's 435 districts has
a GENERAL election every cycle by law. That's a geographic/calendar fact,
not sourced candidate data, so it's derived here from the already-Census-
sourced District table (see app/geo/load_boundaries.py) plus Election Day's
fixed federal date, rather than hand-entered per district. This is what lets
every district show its real, correctly-dated race on the map even before
its candidates have been individually sourced — the same principle CLAUDE.md
applies to "not yet happened" elsewhere: absence of candidate data must not
make a real, scheduled election look like there's no race at all.

Candidates are NOT created here — those come from races_candidates.csv or
ingestion.load_civicapi, sourced and cited like every other candidate.

PRIMARY races are also NOT created here: which parties field a contested
primary in a given district varies by state/district and must be sourced,
not assumed — ingestion.load_civicapi creates those (and this GENERAL race,
if not already present) as it finds real primary data.

Usage:
  python -m ingestion.seed_house_races
"""
from __future__ import annotations

from datetime import date

from app.db import SessionLocal, init_db
from app.models.election import District, ElectionType, Office, OfficeType, PollClose, Race

# Federal Election Day is fixed by law (the Tuesday after the first Monday
# in November) — not a guess specific to any one state's data. Matches
# derive_general_candidates.py's GENERAL_ELECTION_DATE.
GENERAL_ELECTION_DATE = date(2026, 11, 3)


def _ensure_general_poll_close(db, state_fips: str) -> None:
    """Reuse whatever poll-close time(s) are already sourced for this
    state's 2026 calendar (poll hours are set by statute, not per election)
    — same approach as derive_general_candidates.py. If nothing's been
    sourced for this state yet (no Senate/Governor race this cycle),
    leaves it unset; calendar_service.effective_status() already treats a
    race with no PollClose data as UPCOMING rather than guessing, so this
    is honest, not silently wrong.
    """
    existing = (
        db.query(PollClose)
        .filter(PollClose.state_fips == state_fips, PollClose.election_date == GENERAL_ELECTION_DATE)
        .first()
    )
    if existing is not None:
        return
    template_rows = db.query(PollClose).filter(PollClose.state_fips == state_fips).all()
    seen_regions: set[str | None] = set()
    for tpl in template_rows:
        if tpl.region_label in seen_regions:
            continue
        seen_regions.add(tpl.region_label)
        db.add(PollClose(
            state_fips=state_fips,
            election_date=GENERAL_ELECTION_DATE,
            local_close_time=tpl.local_close_time,
            timezone=tpl.timezone,
            region_label=tpl.region_label,
            # Real per-state fact (see PollClose.reports_progressively),
            # not per-election -- carried over from the template row rather
            # than left at the model's False default, or a state confirmed
            # to report progressively (e.g. Kentucky) would silently read
            # as "withholds until fully closed" for its general just
            # because that row was inferred rather than loaded from the CSV.
            reports_progressively=tpl.reports_progressively,
            notes=(
                "Poll-close time inferred from this state's other 2026 election(s) — "
                "poll hours are set by statute, not per election."
            ),
        ))


def seed(db) -> dict:
    stats = {"offices_created": 0, "races_created": 0}
    for d in db.query(District).all():
        office = (
            db.query(Office)
            .filter(
                Office.state_fips == d.state_fips,
                Office.type == OfficeType.HOUSE,
                Office.district == d.district_number,
            )
            .first()
        )
        if office is None:
            office = Office(state_fips=d.state_fips, type=OfficeType.HOUSE, district=d.district_number)
            db.add(office)
            db.flush()
            stats["offices_created"] += 1

        race = (
            db.query(Race)
            .filter(
                Race.office_id == office.id,
                Race.election_type == ElectionType.GENERAL,
                Race.is_runoff.is_(False),
            )
            .first()
        )
        if race is None:
            db.add(Race(
                office_id=office.id, election_type=ElectionType.GENERAL, party=None,
                election_date=GENERAL_ELECTION_DATE, is_runoff=False,
            ))
            stats["races_created"] += 1
            _ensure_general_poll_close(db, d.state_fips)

    db.commit()
    return stats


if __name__ == "__main__":
    init_db()
    db = SessionLocal()
    try:
        stats = seed(db)
        print(f"Offices created: {stats['offices_created']}; GENERAL races created: {stats['races_created']}")
    finally:
        db.close()
