"""Spain's 2026 Congress/Senate schedule and electoral constants.

Rechecked 2026-11-09 against BOE-A-2026-20742 (Real Decreto 806/2026):
https://www.boe.es/buscar/doc.php?id=BOE-A-2026-20742
The November 29 election is decreed, not awaiting the October 6 decree.
Congress magnitudes must come from its annex, not local population estimates.

Public live results are handled by spain_live_client.py and spain_results_updater.py.
The public RTVE JSON feeds identify the 2026 election and both chambers.
Ibiza and Formentera are separate constituencies from the May 2026 reform
(BOE-A-2026-10881): 209 elected senators in 60 constituencies.

Historical access note: public results ingestion was not implemented here. The Interior Ministry's
October 21 media notice describes an authorised repository (credentials sent
November 17, trial November 18); the user has chosen public sources only.
https://www.interior.gob.es/opencms/es/detalle/articulo/Dispositivo-de-recepcion-de-resultados-provisionales-para-las-Elecciones-Generales-del-29-de-noviembre-de-2026/
The source monitor watches public Interior/RTVE pages but does not turn
historical 2023 totals, polling, test files or page availability into live votes.
The RTVE adapter validates year, chamber, all constituency identities and seat
allocations, and refuses positive rehearsal counts before polls close.

Congress: 350 seats, 176 majority, 52 constituencies, D'Hondt and the
constituency 3% valid-vote threshold (LOREG arts. 162-164).
Senate: candidate-based multi-winner count, separate from party-list Congress
and community-appointed senators (Constitution art. 69, LOREG arts. 165-166).
Polling closes 20:00 local, with the Canary Islands one hour later in absolute
terms than the mainland. Overseas receipt/declaration deadlines are separate.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")

ELECTION_DATE = date(2026, 11, 29)

# Published decree reverified on November 9; this is not a results status.
DECREE_URL = "https://www.boe.es/buscar/doc.php?id=BOE-A-2026-20742"
SENATE_REFORM_URL = "https://www.boe.es/buscar/doc.php?id=BOE-A-2026-10881"
ELECTION_STATUS = "DECREED"

CONGRESS_TOTAL_SEATS = 350
CONGRESS_MAJORITY_SEATS = 176
CONGRESS_CONSTITUENCY_COUNT = 52  # 50 provinces + Ceuta + Melilla
CONGRESS_THRESHOLD_PCT = 3.0  # per-constituency valid-vote threshold, LOREG Art. 163

SENATE_ELECTED_SEATS_TOTAL = 209
SENATE_CONSTITUENCY_COUNT = 60

# Real standard polling hours under LOREG Art. 86 (09:00-20:00 local) --
# re-verify against the real decree/official guidance before the actual
# election for any exceptional arrangement, per this module's own
# "NOT YET IMPLEMENTED" list not currently covering a confirmed override.
POLL_OPEN_LOCAL = time(9, 0)
POLL_CLOSE_LOCAL = time(20, 0)

# Mainland Spain, the Balearics, Ceuta and Melilla all share Europe/
# Madrid; only the Canary Islands use the real, separate Atlantic/
# Canary zone (one hour behind mainland Spain) -- same real "more than
# one close instant" shape calendar_service.py already handles for
# split-timezone US states, reimplemented here as a small, DB-free
# pure-function pair rather than importing that PollClose-model-coupled
# module.
MAINLAND_TIMEZONE = "Europe/Madrid"
CANARY_TIMEZONE = "Atlantic/Canary"


@dataclass(frozen=True)
class PollClose:
    zone_label: str
    timezone: str
    close_et: datetime


def poll_closes_et(election_date: date = ELECTION_DATE) -> list[PollClose]:
    """Real poll-close instants for both real Spanish zones, converted
    to America/New_York only at the edge (zoneinfo-based, never a
    browser-local date construction or a fixed ET-offset string) --
    same real rule CLAUDE.md's own "Time zones" section requires."""
    zones = [("Mainland / Balearics / Ceuta / Melilla", MAINLAND_TIMEZONE), ("Canary Islands", CANARY_TIMEZONE)]
    return [
        PollClose(
            zone_label=label,
            timezone=tz,
            close_et=datetime.combine(election_date, POLL_CLOSE_LOCAL, tzinfo=ZoneInfo(tz)).astimezone(EASTERN),
        )
        for label, tz in zones
    ]


def all_polls_closed(now: datetime, election_date: date = ELECTION_DATE) -> bool:
    """True only once the LATEST real zone (Canary Islands, being one
    hour behind the mainland, closes last in absolute UTC terms) has
    actually closed -- never inferred from the calendar date alone.
    `now` must be timezone-aware; Python compares aware datetimes
    correctly across zones without any manual conversion."""
    return all(now >= pc.close_et for pc in poll_closes_et(election_date))
