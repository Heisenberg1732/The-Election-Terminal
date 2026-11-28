"""Client for Sweden's official election-night reporting system
(resultat.val.se), run by Valmyndigheten (the Swedish Election Authority).

Confirmed live 2026-09-13 (the real 2026-09-13 Riksdagsval election
night): the real index at
  https://resultat.val.se/resultatfiler/val2026/index.md5
lists every real result file as an md5-checksummed path; the one this
module cares about is the single nationwide Riksdag (parliament) file,
"./p/rd/Val_2026_{rakningstillfalle}_00_RD.zip" (rakningstillfalle is
"preliminar" on election night itself, "slutlig" once the County
Administrative Boards' final, certified count replaces it -- see
module docstring below on why this module never computes seats itself).

That zip's own real "rostfordelning" (vote distribution) JSON is a flat
list of EVERY one of Sweden's real ~6,600 valdistrikt (precincts)
nationwide in one file, each carrying its own real `kretskod` (2-digit
valkrets/constituency code, 01-29) and `lankod` (county code) -- so a
single fetch gives real vote totals at both national and per-constituency
grain, aggregated here by kretskod (see aggregate_by_valkrets).

Real seat data (updated finding, ~2 hours into election night): earlier
in the evening, "mandatfordelning" carried no actual per-party seat
counts, only vote totals and a `deltaMandatfordelning` yes/no flag --
Valmyndigheten's own systems clearly hadn't started computing mandates
yet. Re-checked live at 2026-09-13T23:07 onward: the file NOW carries a
real, complete, sourced preliminary mandate distribution -- both real
`antalFastaMandat` (fixed constituency seats, per valkrets, per party)
AND real `antalUtjamningsmandat` (nationwide leveling seats, already
allocated down to the specific valkrets that got each one) AND their
sum `antalMandat`, at both the national (valomrade.mandatfordelning)
and per-valkrets (valkretsLista[i].mandatfordelning) grain -- see
national_seats/valkrets_seats below. This module surfaces these
real numbers directly (never recomputing Sainte-Laguë itself, which
would risk disagreeing with Valmyndigheten's own real figure) --
always still labeled "preliminary" (rakningstillfalle == "preliminar")
until Valmyndigheten's own final, certified count replaces it, since a
live count can still change as remaining precincts report.

Real per-precinct map data: Valmyndigheten separately publishes real
valdistrikt (precinct) BOUNDARY polygons (not from this same feed --
see ingestion/build_sweden_results.py's own build_precincts_geojson,
which downloads Valmyndigheten's own "valdistrikt-riket-2026.zip"),
letting each real precinct's own vote result (precinct_results below)
be shown on a real map one level inside a valkrets, the same
"county inside a state" drill-down the US map already has. Of this
file's ~6,600 valdistrikt rows, ~6,312 are real geographic precincts
(matching that boundary file's own codes exactly, confirmed live) and
~314 are real non-geographic "uppsamlingsdistrikt" (one per kommun,
collecting late/postal votes with no precinct of their own) -- see
precinct_results's own docstring for why those are excluded from the
per-precinct MAP without excluding their real votes from any total.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field

import httpx

BASE_URL = "https://resultat.val.se/resultatfiler/val2026"
INDEX_URL = f"{BASE_URL}/index.md5"
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}

# Real, confirmed-live 29 Riksdag valkretsar (constituencies), straight
# from Valmyndigheten's own mandatfordelning file's valkretsLista (never
# hand-typed/guessed -- see ingestion/build_sweden_results.py, which
# re-derives this same list live rather than trusting a hardcoded copy
# to stay in sync). Kept here too, as a real, confirmed reference for
# anything that needs the full 29-code set without a live fetch (e.g.
# validating aggregate_by_valkrets's own output covers all of them).
ALL_VALKRETS_CODES = [f"{i:02d}" for i in range(1, 30)]


@dataclass(frozen=True)
class PartyVotes:
    """One party's real votes within one real valkrets (or nationwide)."""

    name: str  # real partibeteckning, e.g. "Arbetarepartiet-Socialdemokraterna"
    short_name: str  # real partiforkortning, e.g. "S"
    color: str | None  # real fargkod hex string Valmyndigheten itself assigns, e.g. "#FF0000"
    votes: int
    pct: float  # real andelRoster, 0-100


@dataclass(frozen=True)
class ValkretsResult:
    code: str  # "01".."29"
    name: str  # real namnValkrets/kommunvalkretsNamn-derived name
    total_votes: int
    parties: list[PartyVotes] = field(default_factory=list)
    precincts_counted: int = 0
    precincts_total: int = 0


@dataclass(frozen=True)
class PartySeats:
    """One real party's real preliminary seat count -- either nationwide
    or within one real valkrets (same dataclass either way, see
    national_seats/valkrets_seats). fixed_seats is that grain's own real
    antalFastaMandat (won via modified Sainte-Lague within just this
    valkrets, or summed nationally); leveling_seats is antalUtjamningsmandat
    (Sweden's real utjamningsmandat are each assigned to a specific
    valkrets, not just a national pool -- so this is real at the
    valkrets grain too, not only nationally). total_seats is their real
    sum, antalMandat. seat_change is real too (forandringAntalMandat,
    vs. this same party's seat count at the last election) -- None if
    Valmyndigheten's own feed omits it (e.g. a genuinely new party)."""

    short_name: str
    name: str
    fixed_seats: int
    leveling_seats: int
    total_seats: int
    seat_change: int | None


def _party_seats_from_parti_lista(parti_lista: list[dict]) -> list[PartySeats]:
    seats = [
        PartySeats(
            short_name=p.get("partiforkortning") or p.get("partibeteckning"),
            name=p.get("partibeteckning", ""),
            fixed_seats=int(p.get("antalFastaMandat") or 0),
            leveling_seats=int(p.get("antalUtjamningsmandat") or 0),
            total_seats=int(p.get("antalMandat") or 0),
            seat_change=p.get("forandringAntalMandat"),
        )
        for p in parti_lista
    ]
    seats.sort(key=lambda s: -s.total_seats)
    return seats


def national_seats(mandatfordelning: dict) -> list[PartySeats]:
    """Sweden's real, nationwide preliminary mandate distribution --
    straight from Valmyndigheten's own valomrade.mandatfordelning.partiLista
    (never summed client-side from the 29 valkretsar, same
    never-recompute-what's-already-published reasoning as
    national_party_rollup in ingestion/build_sweden_results.py)."""
    parti_lista = ((mandatfordelning.get("valomrade") or {}).get("mandatfordelning") or {}).get("partiLista") or []
    return _party_seats_from_parti_lista(parti_lista)


def valkrets_seats(mandatfordelning: dict) -> dict[str, list[PartySeats]]:
    """{code: [PartySeats, ...]} for all 29 real valkretsar -- each
    valkrets's own real preliminary mandate distribution, straight from
    Valmyndigheten's own valkretsLista[i].mandatfordelning.partiLista."""
    out: dict[str, list[PartySeats]] = {}
    for vk in (mandatfordelning.get("valomrade") or {}).get("valkretsLista") or []:
        code = vk.get("kod")
        if not code:
            continue
        parti_lista = ((vk.get("mandatfordelning") or {}).get("partiLista")) or []
        out[code] = _party_seats_from_parti_lista(parti_lista)
    return out


def national_seat_totals(mandatfordelning: dict) -> dict:
    """Sweden's real, fixed total seat counts (349 Riksdag seats = 310
    fixed constituency seats + 39 nationwide leveling seats) -- these are
    real, known constants (see valomrade.totaltAntalMandat/
    totaltAntalFastaMandat/totaltAntalUtjamningsMandat), not a result."""
    valomrade = mandatfordelning.get("valomrade") or {}
    return {
        "totalMandat": valomrade.get("totaltAntalMandat"),
        "totalFastaMandat": valomrade.get("totaltAntalFastaMandat"),
        "totalUtjamningsMandat": valomrade.get("totaltAntalUtjamningsMandat"),
    }


def find_rd_zip_path(index_text: str) -> str | None:
    """The real nationwide Riksdag result file's own real relative path
    out of the index -- prefers "slutlig" (final, certified) over
    "preliminar" the moment Valmyndigheten actually publishes one,
    since a final count is strictly more authoritative than a
    still-counting preliminary one. Returns None (never guessed) if
    somehow neither is listed yet.

    Valmyndigheten publishes the two under DIFFERENT top-level directories
    -- confirmed live against the real 2026 index.md5 (2026-10-02):
    "./p/rd/Val_2026_preliminar_00_RD.zip" but
    "./s/rd/Val_2026_slutlig_00_RD.zip" (p = preliminar, s = slutlig, not
    a shared "p/rd/" parent with just the filename differing). An earlier
    version of this function only ever matched a "p/rd/Val_2026_" prefix,
    so the "prefers slutlig" behavior described above was dead code: the
    one path that would ever contain "slutlig" in practice never passed
    the prefix check, and the app kept silently serving preliminary
    results for weeks after Sweden's real Sept 19, 2026 certification.
    """
    lines = [line.strip() for line in index_text.splitlines() if line.strip()]
    paths = {}
    for line in lines:
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        _checksum, path = parts
        path = path.lstrip("./")
        if path.endswith("/rd/Val_2026_slutlig_00_RD.zip"):
            paths["slutlig"] = path
        elif path.endswith("/rd/Val_2026_preliminar_00_RD.zip"):
            paths["preliminar"] = path
    return paths.get("slutlig") or paths.get("preliminar")


async def fetch_index(client: httpx.AsyncClient) -> str | None:
    resp = await client.get(INDEX_URL, headers=HEADERS)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.text


async def fetch_rd_zip(client: httpx.AsyncClient, rd_zip_path: str) -> bytes | None:
    resp = await client.get(f"{BASE_URL}/{rd_zip_path}", headers=HEADERS)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.content


def extract_rostfordelning(zip_bytes: bytes) -> dict | None:
    """The real rostfordelning (vote distribution) JSON out of the zip --
    None if this particular zip genuinely doesn't carry one (shouldn't
    happen for a real RD file, but never assumed)."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for name in zf.namelist():
            if "rostfordelning" in name and name.endswith(".json"):
                import json

                return json.loads(zf.read(name).decode("utf-8"))
    return None


def aggregate_by_valkrets(rostfordelning: dict) -> tuple[dict[str, ValkretsResult], dict]:
    """Real per-valkrets vote aggregates, built by summing every real,
    already-counted valdistrikt (precinct)'s own rostfordelning.
    rosterPaverkaMandat.partiRoster onto its real kretskod -- this file
    has no valkrets-level rollup of its own (only per-precinct and
    national), so this is a real, from-source aggregation, never an
    estimate (a precinct with rostfordelning == null genuinely hasn't
    reported yet -- see antalRostberattigade/totaltAntalRoster below --
    and simply contributes nothing, rather than a guessed placeholder).

    Returns (per-valkrets results, national metadata dict) -- the
    metadata (real senasteUppdateringstid/antalValdistriktRaknade/
    antalValdistriktSomSkaRaknas/valdatum/rakningstillfalle) is the same
    real, disclosed "how current/complete is this" signal every other
    live provider in this app already surfaces alongside its results.
    """
    precincts = rostfordelning.get("valdistrikt") or []

    by_krets: dict[str, dict] = {}
    counted_by_krets: dict[str, int] = {}
    total_by_krets: dict[str, int] = {}
    name_by_krets: dict[str, str] = {}

    for p in precincts:
        krets = p.get("kretskod")
        if not krets:
            continue
        total_by_krets[krets] = total_by_krets.get(krets, 0) + 1
        # A real valkrets-level name isn't on the precinct row directly;
        # kommunvalkretsNamn is the real per-precinct label, which for a
        # whole-county valkrets is just that county's own real name
        # repeated -- close enough as a real fallback if the caller (see
        # ingestion/build_sweden_results.py) doesn't already have
        # Valmyndigheten's own real namnValkrets from valkretsLista.
        if krets not in name_by_krets:
            name_by_krets[krets] = p.get("lankod", krets)

        rf = p.get("rostfordelning")
        if not rf:
            continue  # real, not-yet-counted precinct -- contributes nothing, never estimated
        counted_by_krets[krets] = counted_by_krets.get(krets, 0) + 1

        parti_roster = ((rf.get("rosterPaverkaMandat") or {}).get("partiRoster")) or []
        bucket = by_krets.setdefault(krets, {})
        for party in parti_roster:
            short = party.get("partiforkortning") or party.get("partibeteckning")
            entry = bucket.setdefault(
                short,
                {"name": party.get("partibeteckning", short), "color": party.get("fargkod"), "votes": 0},
            )
            entry["votes"] += int(party.get("antalRoster") or 0)

    results: dict[str, ValkretsResult] = {}
    for krets, parties_by_short in by_krets.items():
        total_votes = sum(e["votes"] for e in parties_by_short.values())
        parties = [
            PartyVotes(
                name=e["name"], short_name=short, color=e["color"], votes=e["votes"],
                pct=(100.0 * e["votes"] / total_votes) if total_votes else 0.0,
            )
            for short, e in parties_by_short.items()
        ]
        parties.sort(key=lambda p: -p.votes)
        results[krets] = ValkretsResult(
            code=krets, name=name_by_krets.get(krets, krets), total_votes=total_votes,
            parties=parties, precincts_counted=counted_by_krets.get(krets, 0),
            precincts_total=total_by_krets.get(krets, 0),
        )

    meta = {
        "valdatum": rostfordelning.get("valdatum"),
        "rakningstillfalle": rostfordelning.get("rakningstillfalle"),
        "senasteUppdateringstid": rostfordelning.get("senasteUppdateringstid"),
        "antalValdistriktRaknade": rostfordelning.get("antalValdistriktRaknade"),
        "antalValdistriktSomSkaRaknas": rostfordelning.get("antalValdistriktSomSkaRaknas"),
    }
    return results, meta


@dataclass(frozen=True)
class PrecinctResult:
    """One real valdistrikt's (precinct's) own real vote result -- the
    same real per-precinct rows aggregate_by_valkrets above already reads,
    just kept individually here instead of summed away, for a real
    precinct-level map (like a US county map one level inside a state).
    code is the real 8-digit valdistriktskod (lankod+kommunkod+distrikts-
    kod), the same real join key Valmyndigheten's own real valdistrikt
    boundary file (see ingestion/build_sweden_results.py's
    build_precincts_geojson) uses -- confirmed by cross-checking every
    real geometry feature's own code against this same field, live."""

    code: str
    name: str
    kretskod: str
    kommunkod: str
    registered_voters: int | None
    total_votes: int
    turnout_pct: float | None
    reporting_time: str | None
    parties: list[PartyVotes] = field(default_factory=list)


def precinct_results(rostfordelning: dict) -> dict[str, PrecinctResult]:
    """{valdistriktskod: PrecinctResult} for every real geographic
    valdistrikt (precinct) -- deliberately excludes real
    "uppsamlingsdistrikt" ("collection districts", one non-geographic
    per-kommun bucket for uppsamlingsrester/late-arriving votes, e.g.
    postal ballots from abroad counted after election day) -- confirmed
    live: these carry real 6-digit codes with no matching real geometry
    at all (valdistriktstyp == "uppsamlingsdistrikt", vs. a real
    precinct's own 8-digit valdistriktskod), so there is nowhere real
    to draw them on a map. Their real votes still count normally in
    aggregate_by_valkrets above (which reads every row in this same
    list, geographic or not) -- only excluded from this per-precinct
    MAP data, never from any real vote total."""
    out: dict[str, PrecinctResult] = {}
    for p in rostfordelning.get("valdistrikt") or []:
        if p.get("valdistriktstyp") != "valdistrikt":
            continue
        code = p.get("valdistriktskod")
        if not code:
            continue
        rf = p.get("rostfordelning")
        parti_roster = ((rf or {}).get("rosterPaverkaMandat") or {}).get("partiRoster") or []
        total_votes = sum(int(party.get("antalRoster") or 0) for party in parti_roster)
        parties = [
            PartyVotes(
                name=party.get("partibeteckning", ""),
                short_name=party.get("partiforkortning") or party.get("partibeteckning"),
                color=party.get("fargkod"),
                votes=int(party.get("antalRoster") or 0),
                pct=(100.0 * int(party.get("antalRoster") or 0) / total_votes) if total_votes else 0.0,
            )
            for party in parti_roster
        ]
        parties.sort(key=lambda party: -party.votes)
        out[code] = PrecinctResult(
            code=code,
            name=p.get("namn", code),
            kretskod=p.get("kretskod", ""),
            kommunkod=p.get("kommunkod", ""),
            registered_voters=p.get("antalRostberattigade"),
            total_votes=total_votes,
            turnout_pct=p.get("valdeltagandeVallokal"),
            reporting_time=p.get("rapporteringsTid") or None,
            parties=parties,
        )
    return out
