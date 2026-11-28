"""Versioned source configuration and readiness for the countries whose official counts are collected live (Brazil, Israel).

One place records, per election and round: who publishes the count, the verified public host, the election/round identifiers, the schema version, the real timezone, the rate
policy and -- separately from whether the code exists -- how far that source has actually been verified. A source is only as ready as its evidence:

    discovered -> schema_verified -> mappings_verified -> replay_verified -> production_endpoint_verified -> live_verified -> official_final

`replay_verified` means the parser and builder reproduce a captured official-format file offline. `live_verified` means real in-progress returns were collected and compared with
the authority's own page. A historical replay, an empty production file or a guessed URL is never `live_verified`; the readiness and the evidence below say exactly what was seen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from zoneinfo import ZoneInfo

READINESS = (
    "discovered", "schema_verified", "mappings_verified", "replay_verified", "production_endpoint_verified", "live_verified", "official_final",
)


@dataclass(frozen=True)
class RoundSource:
    """One election event (a round) of one contest."""
    round: int
    election_code: int | None            # the authority's own code for the event; None when it has not been verified
    election_date: date
    office: str                          # office code in the authority's configuration (Brazil: "1" = President)
    hosts: tuple[str, ...]               # the only hosts this source may be fetched from
    schema: str
    readiness: str
    evidence: tuple[str, ...]            # what was actually observed, dated


@dataclass(frozen=True)
class CountrySource:
    country: str
    authority: str
    timezone: str
    max_requests_per_second: float       # OUR ceiling, far below the publisher's
    rounds: tuple[RoundSource, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def round(self, number: int) -> RoundSource:
        for r in self.rounds:
            if r.round == number:
                return r
        raise KeyError(f"{self.country} has no round {number}")


BRAZIL = CountrySource(
    country="BRA",
    authority="Tribunal Superior Eleitoral (TSE)",
    timezone="America/Sao_Paulo",
    # TSE documents a ceiling of 100 requests per IP per second and a renewable 10-minute block for exceeding it (and for repeated 404s). That is a ceiling, not a target.
    max_requests_per_second=3.0,
    rounds=(
        RoundSource(
            round=1, election_code=6257, election_date=date(2026, 10, 4), office="1", hosts=("resultados.tse.jus.br",), schema="ea20-unified-1",
            readiness="replay_verified",
            evidence=(
                "2026-10-25: oficial/comum/config/ele-c.json lists cd 6257 (cdt2 6258) for the 04/10/2026 federal election; presidential office cp.cd 1",
                "2026-10-25: br/sp/zz -c0001-e006257-u.json returned 200 and identified election 6257, round 1, official environment, totalisation final (tf=s, and=f)",
                "parser and builder reproduce these captured files offline (tests/fixtures/tse/)",
            ),
        ),
        RoundSource(
            round=2, election_code=6258, election_date=date(2026, 10, 25), office="1", hosts=("resultados.tse.jus.br",), schema="ea20-unified-1",
            readiness="production_endpoint_verified",
            evidence=(
                "2026-10-25: br/uf/zz -c0001-e006258-u.json return 200 with election 6258, round 2, official environment and ZERO votes counted (no returns published yet)",
                "These checks establish the endpoint and schema, not that real runoff returns have begun; live_verified needs real in-progress counts compared with TSE's own page",
            ),
        ),
    ),
    notes=(
        "Round-1 and round-2 files are separate events and are never merged: an empty round-2 file does not erase round 1 and round-1 totals are never shown as round 2.",
        "State-office feeds (governor, senate, deputies) use their own event configuration; presidential office 0001 is never reused for them.",
    ),
)

ISRAEL = CountrySource(
    country="ISR",
    authority="Central Elections Committee (CEC)",
    timezone="Asia/Jerusalem",
    max_requests_per_second=1.0,
    rounds=(
        RoundSource(
            round=1, election_code=None, election_date=date(2026, 10, 27), office="knesset-list", hosts=("data.gov.il",), schema="ckan-votes-knesset",
            readiness="discovered",
            evidence=(
                "2026-10-25: data.gov.il package votes-knesset returned 200 with 17 resources named for Knessets 16-25; none for the 26th",
                "2026-10-25: https://cdn-votes26.bechirot.gov.il/cityresults timed out and gov.il returned 403 from this network: the official live results host/schema is NOT verified",
                "Historical resources are never used as 2026 results; this source stays pending until the current CEC publication is found with an ordinary browser and its schema recorded",
            ),
        ),
    ),
    notes=(
        "The scheduled date (27 Oct 2026) comes from the existing app configuration and must be confirmed against the CEC timetable (gov.il time--table-26) before activation.",
        "data.gov.il (CKAN) may lag election night; it is a fallback/archive route only after its timeliness has been demonstrated.",
    ),
)

SOURCES = {"BRA": BRAZIL, "ISR": ISRAEL}


def source(country: str) -> CountrySource:
    return SOURCES[country.upper()]


def readiness_report() -> dict[str, dict]:
    """{country: {round: {"readiness": ..., "live_verified": bool}}} for operators and tests."""
    return {
        c.country: {r.round: {"readiness": r.readiness, "live_verified": READINESS.index(r.readiness) >= READINESS.index("live_verified"), "election_code": r.election_code} for r in c.rounds}
        for c in SOURCES.values()
    }
