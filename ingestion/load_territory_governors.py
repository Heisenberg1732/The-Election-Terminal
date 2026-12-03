"""Load the governor elections of the U.S. territories into the database, so they behave like states.

Territories elect their governors in the cycles below; only a territory with a governor election in a cycle is in that cycle's Governor map:
  2026: Guam, the U.S. Virgin Islands, the Northern Mariana Islands (results built here, from each territory's own election office)
  2028: Puerto Rico, American Samoa (no candidates have declared that the sources list yet: the race is on the calendar, nothing more)

What is loaded (all idempotent; re-run to refresh):
  * State rows (FIPS 66, 78, 69, 72, 60) with their time zones; County rows are each territory's real subdivisions -- Guam's 19 villages, the Virgin Islands' two election districts
    (St. Croix; St. Thomas-St. John, drawn from the Census counties of those islands), the Northern Marianas' four municipalities, Puerto Rico's 78 municipios, American Samoa's districts --
    geometry from the Census cartographic boundary files already on disk.
  * The governor Office, its Races, Candidates, poll-close times and Result snapshots, from ingestion/territory_data/*.json, which the extract_* scripts write from the official result files:
      extract_guam_2026_governor   (Guam Election Commission: official, certified)
      extract_usvi_2026_governor   (Elections System of the Virgin Islands: official; certified 13 Nov 2026)
      extract_cnmi_2026_governor   (Commonwealth Election Commission: general certified 6 Nov; the 20 Nov runoff is UNOFFICIAL until absentee ballots close 4 Dec)

County-level limits, stated honestly (never filled in): the Virgin Islands publish results only by district (not by island); the Northern Marianas count early-voting and absentee ballots for the whole
Commonwealth, so an island's figures are its election-day votes; the Northern Islands' voters vote early or absentee only, so that municipality has no figures and is left off the map.

Run: python -m ingestion.load_territory_governors [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import unicodedata
from datetime import date, datetime, time
from pathlib import Path

import geopandas as gpd

from app.db import SessionLocal
from app.models.election import (
    Candidate, CallBasis, County, CountyVoterRegistration, ElectionType, Office, OfficeType, Place, PollClose, Race, RaceStatus, ResultSnapshot, State,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "ingestion" / "territory_data"
BOUNDARIES = ROOT / "data" / "boundaries"

TERRITORIES = [
    ("66", "Guam", "GU", "Pacific/Guam"),
    ("78", "U.S. Virgin Islands", "VI", "America/St_Thomas"),
    ("69", "Northern Mariana Islands", "MP", "Pacific/Saipan"),
    ("72", "Puerto Rico", "PR", "America/Puerto_Rico"),
    ("60", "American Samoa", "AS", "Pacific/Pago_Pago"),
]
GUAM_VILLAGES = {      # the commission's village heading, without accents -> Census county-subdivision GEOID
    "AGANA HEIGHTS": "6601004650", "ASSAN-MA'INA": "6601013100", "BARRIGADA": "6601017650", "CHALAN PAGO/ORDOT": "6601026100", "DEDEDO": "6601028050",
    "HAGATNA": "6601034800", "HUMATAK": "6601035528", "HAGAT": "6601034653", "INALAHAN": "6601035503", "MALESSO'": "6601044403", "MANGILAO": "6601046250",
    "MONGMONG/TOTO/MAITE": "6601051450", "PITI": "6601059250", "SINAJANA": "6601065750", "SANTA RITA-SUMAI": "6601062828", "TALO'FO'FO'": "6601069650",
    "TAMUNING": "6601071600", "YIGO": "6601083300", "YONA": "6601084600",
}


def guam_village(heading: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFKD", heading) if not unicodedata.combining(c))
    return GUAM_VILLAGES[plain]


USVI_DISTRICTS = {"STX": "78010", "STT-STJ": "78030"}      # the St. Thomas-St. John district is stored under St. Thomas' county code (its geometry is St. Thomas + St. John)
CNMI_ISLANDS = {"Saipan": "69110", "Tinian": "69120", "Rota": "69100"}


def read(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def shapefile(folder: str) -> gpd.GeoDataFrame:
    path = next((BOUNDARIES / folder).glob("*.shp"))
    return gpd.read_file(path).to_crs(4326)


def geojson_of(geometry) -> str:
    return gpd.GeoSeries([geometry], crs=4326).to_json()


# ---- states, counties --------------------------------------------------------------------------------------------------------------------------------------------------------------

def load_states(db) -> None:
    for fips, name, abbr, tz in TERRITORIES:
        row = db.get(State, fips)
        if row is None:
            db.add(State(fips=fips, name=name, abbr=abbr, timezone_ids=tz))
        else:
            row.name, row.abbr, row.timezone_ids = name, abbr, tz
    db.flush()


def upsert_county(db, fips: str, state_fips: str, name: str, geometry, timezone: str | None = None) -> None:
    row = db.get(County, fips)
    if row is None:
        db.add(County(fips=fips, state_fips=state_fips, name=name, geometry_geojson=geojson_of(geometry), timezone=timezone))
    else:
        row.name, row.geometry_geojson = name, geojson_of(geometry)


def load_counties(db) -> None:
    counties = shapefile("cb_us_county_500k")
    subdivisions = shapefile("cb_us_cousub_500k")
    for _, row in subdivisions[subdivisions.STATEFP == "66"].iterrows():                       # Guam: the 19 villages
        upsert_county(db, row["GEOID"], "66", row["NAME"], row.geometry)
    stx = counties[counties.GEOID == "78010"].iloc[0]
    upsert_county(db, "78010", "78", "St. Croix", stx.geometry)
    islands = counties[counties.GEOID.isin(["78020", "78030"])]
    upsert_county(db, "78030", "78", "St. Thomas–St. John", islands.geometry.union_all() if hasattr(islands.geometry, "union_all") else islands.geometry.unary_union)
    for _, row in counties[counties.STATEFP.isin(["69", "72", "60"])].iterrows():              # Northern Marianas, Puerto Rico, American Samoa
        if row["GEOID"] == "69085":
            continue       # the Northern Islands: an uninhabited chain 600 km long whose voters vote early or absentee only. Drawn, it would shrink Saipan, Tinian and Rota (where every election-day vote was cast) to specks.
        upsert_county(db, row["GEOID"], row["STATEFP"], row["NAME"], row.geometry)
    gone = db.get(County, "69085")
    if gone is not None:
        db.delete(gone)
    db.flush()


# ---- offices, races, candidates, results -------------------------------------------------------------------------------------------------------------------------------------

def governor_office(db, state_fips: str, previous_party: str | None, background: str | None = None) -> Office:
    office = db.query(Office).filter_by(state_fips=state_fips, type=OfficeType.GOVERNOR).first()
    if office is None:
        office = Office(type=OfficeType.GOVERNOR, state_fips=state_fips)
        db.add(office)
    office.previous_party = previous_party
    if background is not None:
        office.election_background = background
    db.flush()
    return office


def race_for(db, office: Office, election_type: ElectionType, when: date, party: str | None = None, runoff: bool = False) -> Race:
    race = db.query(Race).execution_options(all_election_years=True).filter_by(office_id=office.id, election_type=election_type, election_date=when, party=party, is_runoff=runoff).first()
    if race is None:
        race = Race(office_id=office.id, election_type=election_type, election_date=when, party=party, is_runoff=runoff, status=RaceStatus.UPCOMING)
        db.add(race)
        db.flush()
    return race


def candidate_for(db, race: Race, name: str, party: str, incumbent: bool = False) -> Candidate:
    row = db.query(Candidate).filter_by(race_id=race.id, name=name).first()
    if row is None:
        row = Candidate(race_id=race.id, name=name, party=party, incumbent=incumbent)
        db.add(row)
        db.flush()
    else:
        row.party, row.incumbent = party, incumbent
    return row


def write_results(db, race: Race, candidates: dict[str, Candidate], statewide: dict[str, int], counties: dict[str, dict[str, int]], *, stamp: datetime, final: bool, provider: str,
                  winner: str | None = None, denominators: dict[str, int] | None = None, basis: str = "source_progress") -> None:
    """Replace the race's snapshots: one statewide row per candidate and one row per county that has figures. Percentages are of every vote cast in that place (write-ins included),
    exactly as the offices print them."""
    db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).delete()
    denominators = denominators or {}

    def add(county_fips: str | None, votes: dict[str, int], total: int) -> None:
        for name, candidate in candidates.items():
            count = votes.get(name)
            if count is None:
                continue
            db.add(ResultSnapshot(race_id=race.id, county_fips=county_fips, candidate_id=candidate.id, votes=count, vote_pct=(count / total) if total else None,
                                  pct_reporting=1.0 if final else 0.0, timestamp=stamp, is_final=final, winner=(name == winner) if winner and county_fips is None else None,
                                  reporting_basis=basis, source_published_at=stamp, source_provider=provider))

    add(None, statewide, denominators.get("statewide") or sum(statewide.values()))
    for fips, votes in counties.items():
        add(fips, votes, denominators.get(fips) or sum(votes.values()))


def finish(race: Race, *, final: bool, stamp: datetime) -> None:
    race.status = RaceStatus.CALLED if final else RaceStatus.LIVE
    if final:
        race.call_basis = CallBasis.PROVIDER_FINAL
        race.called_at = stamp
        race.final_check_completed_at = stamp


def poll_close(db, state_fips: str, when: date, close: time, tz: str, notes: str) -> None:
    row = db.query(PollClose).filter_by(state_fips=state_fips, election_date=when).first()
    if row is None:
        db.add(PollClose(state_fips=state_fips, election_date=when, local_close_time=close, timezone=tz, notes=notes))
    else:
        row.local_close_time, row.timezone, row.notes = close, tz, notes


# ---- Guam -------------------------------------------------------------------------------------------------------------------------------------------------------------------------

def load_guam(db) -> None:
    data = read("guam_2026_governor_by_village.json")["elections"]
    office = governor_office(db, "66", "DEM")
    poll_close(db, "66", date(2026, 8, 1), time(20, 0), "Pacific/Guam", "Guam polls 7:00 a.m.-8:00 p.m. ChST (The Green Papers' Guam 2026 page); the primary hours are the general election's.")
    poll_close(db, "66", date(2026, 11, 3), time(20, 0), "Pacific/Guam", "Guam polls 7:00 a.m.-8:00 p.m. ChST (The Green Papers' Guam 2026 page).")
    plans = [
        ("primary", "DEM", ElectionType.PRIMARY, date(2026, 8, 1), datetime(2026, 8, 17, 16, 14), {"TERLAJE/PEREZ": ("Therese Terlaje", "DEM"), "TENORIO/MUNA-BARNES": ("Josh Tenorio", "DEM"), "SAN AGUSTIN/SAN NICOLAS": ("Joe S. San Agustin", "DEM")}),
        ("primary", "REP", ElectionType.PRIMARY, date(2026, 8, 1), datetime(2026, 8, 17, 16, 14), {"ADA/CALVO": ("Vicente Ada", "REP"), "BLAS/OKADA": ("Frank F. Blas Jr.", "REP")}),
        ("general", "GENERAL", ElectionType.GENERAL, date(2026, 11, 3), datetime(2026, 11, 19, 10, 18), {"ADA/CALVO": ("Vicente Ada", "REP"), "TERLAJE/PEREZ": ("Therese Terlaje", "DEM")}),
    ]
    for election, key, election_type, when, stamp, tickets in plans:
        party = key if key in ("DEM", "REP") else None
        race = race_for(db, office, election_type, when, party)
        block = data[election]
        candidates = {name: candidate_for(db, race, name, p) for name, p in tickets.values()}
        shown = {ticket: tickets[ticket][0] for ticket in tickets}

        def renamed(votes: dict[str, int]) -> dict[str, int]:
            return {shown[t]: n for t, n in votes.items() if t in shown}
        statewide = block["statewide"][key]
        counties = {guam_village(v): renamed(c[key]) for v, c in block["villages"].items()}
        denominators = {guam_village(v): c[key]["_total"] for v, c in block["villages"].items()}
        denominators["statewide"] = statewide["_total"]
        winner = max(renamed(statewide), key=lambda n: renamed(statewide)[n])
        write_results(db, race, candidates, renamed(statewide), counties, stamp=stamp, final=True, winner=winner, denominators=denominators,
                      provider=f"Guam Election Commission, official results ({block['page']})")
        finish(race, final=True, stamp=stamp)


# ---- U.S. Virgin Islands ----------------------------------------------------------------------------------------------------------------------------------------------------

def load_usvi(db) -> None:
    data = read("usvi_2026_governor.json")
    office = governor_office(db, "78", "DEM")
    poll_close(db, "78", date(2026, 8, 1), time(19, 0), "America/St_Thomas", "Virgin Islands polls 7:00 a.m.-7:00 p.m. AST (The Green Papers' Virgin Islands 2026 page); the primary hours are the general election's.")
    poll_close(db, "78", date(2026, 11, 3), time(19, 0), "America/St_Thomas", "Virgin Islands polls 7:00 a.m.-7:00 p.m. AST (The Green Papers' Virgin Islands 2026 page).")
    party = {"Stacey Plaskett": "DEM", "Tregenza Roach": "DEM", "Donna Frett-Gregory": "DEM"}
    # primary (Democratic): territory total = the two official district summaries
    primary = data["primary"]["districts"]
    race = race_for(db, office, ElectionType.PRIMARY, date(2026, 8, 1), "DEM")
    stamp = datetime(2026, 8, 17, 12, 0)
    candidates = {name: candidate_for(db, race, name, "DEM") for name in party}
    totals = {name: sum(d.get(name, 0) for d in primary.values()) for name in party}
    write_results(db, race, candidates, totals, {USVI_DISTRICTS[d]: {n: v for n, v in votes.items() if n in party} for d, votes in primary.items()}, stamp=stamp, final=True,
                  winner=max(totals, key=totals.get), provider="Elections System of the Virgin Islands, official district summaries (vivote.gov), 17 Aug 2026",
                  denominators={"statewide": sum(totals.values()) + sum(d.get("Write-in", 0) for d in primary.values()), **{USVI_DISTRICTS[d]: sum(votes.values()) for d, votes in primary.items()}})
    finish(race, final=True, stamp=stamp)
    # general
    general = data["general"]
    race = race_for(db, office, ElectionType.GENERAL, date(2026, 11, 3), None)
    stamp = datetime(2026, 11, 13, 16, 9)
    parties = {"Stacey Plaskett": "DEM", "Adlah Donastorg Jr.": "IND", "Oakland Benta": "IND", "Warren Mosler": "IND", "Gustav James": "IND"}
    candidates = {name: candidate_for(db, race, name, p) for name, p in parties.items()}
    certified = general["certified_territory"]
    write_results(db, race, candidates, {n: certified[n] for n in parties}, {USVI_DISTRICTS[d]: {n: v for n, v in votes.items() if n in parties} for d, votes in general["districts"].items()},
                  stamp=stamp, final=True, winner="Stacey Plaskett", provider="Elections System of the Virgin Islands, certified results (vivote.gov), 13 Nov 2026",
                  denominators={"statewide": sum(certified.values()), **{USVI_DISTRICTS[d]: sum(votes.values()) for d, votes in general["districts"].items()}})
    finish(race, final=True, stamp=stamp)


# ---- Northern Mariana Islands --------------------------------------------------------------------------------------------------------------------------------------------------

CNMI_BACKGROUND = ("The Commonwealth Election Commission counts early-voting and absentee ballots for the whole Commonwealth, not by island: each island's figures here are its election-day votes only, "
                   "so they do not add up to the Commonwealth total. The Northern Islands' voters vote early or absentee, so that municipality has no figures and is not drawn. The 20 November runoff is unofficial "
                   "until absentee ballots, accepted until 4 December, are counted.")


def load_cnmi(db) -> None:
    data = read("cnmi_2026_governor.json")
    office = governor_office(db, "69", "IND", CNMI_BACKGROUND)
    island_of = data["island_of_district"]
    poll_close(db, "69", date(2026, 11, 3), time(19, 0), "Pacific/Saipan", "Northern Mariana Islands polls 7:00 a.m.-7:00 p.m. ChST (The Green Papers' Northern Mariana Islands 2026 page).")
    poll_close(db, "69", date(2026, 11, 20), time(19, 0), "Pacific/Saipan", "Runoff: polls 7:00 a.m.-7:00 p.m. ChST (The Green Papers' Northern Mariana Islands 2026 page).")
    names = {"Blas Jonathan Tenorio Attao": ("Blas Attao", "IND"), "Ralph DLG Torres": ("Ralph Torres", "REP"), "Lawrence Fejeran Camacho": ("Lawrence Camacho", "IND")}

    def build(block: dict, race: Race, final: bool, stamp: datetime, winner: str | None) -> None:
        candidates = {names[c["ticket"]][0]: candidate_for(db, race, *names[c["ticket"]]) for c in block["candidates"]}
        statewide = {names[c["ticket"]][0]: c["total"] for c in block["candidates"]}
        by_island: dict[str, dict[str, int]] = {}
        for c in block["candidates"]:
            for ed, votes in c["districts"].items():
                island = island_of.get(ed)
                if island and votes is not None:
                    by_island.setdefault(CNMI_ISLANDS[island], {}).setdefault(names[c["ticket"]][0], 0)
                    by_island[CNMI_ISLANDS[island]][names[c["ticket"]][0]] += votes
        source = f"Commonwealth Election Commission ({data['source']})"
        write_results(db, race, candidates, statewide, by_island, stamp=stamp, final=final, winner=winner, provider=f"{source}: {block['status']}",
                      basis="source_progress" if final else "progress_unknown")      # the unofficial runoff: counts, but no figure for how much of the vote is in
        finish(race, final=final, stamp=stamp)

    general = race_for(db, office, ElectionType.GENERAL, date(2026, 11, 3), None)
    build(data["general"], general, True, datetime(2026, 11, 6, 12, 0), None)                  # certified; no ticket reached the required majority, so no winner
    runoff = race_for(db, office, ElectionType.GENERAL, date(2026, 11, 20), None, runoff=True)
    build(data["runoff"], runoff, False, datetime.now().replace(microsecond=0), None)           # unofficial, absentee ballots pending: not called


# ---- 2028 (Puerto Rico, American Samoa): on the calendar, no candidates yet ---------------------------------------------------------------------------------------------------------

def load_2028(db) -> None:
    for fips, previous in (("72", "REP"), ("60", None)):
        office = governor_office(db, fips, previous)
        race = race_for(db, office, ElectionType.GENERAL, date(2028, 11, 7), None)
        race.status = RaceStatus.UPCOMING
    poll_close(db, "72", date(2028, 11, 7), time(15, 0), "America/Puerto_Rico", "Puerto Rico polls close at 3:00 p.m. AST (the island's practice; to be confirmed against the 2028 election notice).")
    poll_close(db, "60", date(2028, 11, 7), time(18, 0), "Pacific/Pago_Pago", "American Samoa polls 6:00 a.m.-6:00 p.m. SST (The Green Papers' American Samoa page, 'reportedly').")


# ---- the tree map's sizes and the map's city pins ----------------------------------------------------------------------------------------------------------------------------------

def load_registration(db) -> None:
    """Registered voters per subdivision (extract_territory_registration): the tree map sizes its tiles by them, as for U.S. counties."""
    data = read("registered_voters.json")
    figures = [(guam_village(v), n, data["guam"]) for v, n in data["guam"]["villages"].items()]
    figures += [(USVI_DISTRICTS[d], n, data["usvi"]) for d, n in data["usvi"]["districts"].items()]
    figures += [(CNMI_ISLANDS[i], n, data["cnmi"]) for i, n in data["cnmi"]["islands"].items()]
    for fips, voters, block in figures:
        row = db.get(CountyVoterRegistration, fips)
        if row is None:
            row = CountyVoterRegistration(county_fips=fips)
            db.add(row)
        row.registered_voters, row.as_of_date, row.source_url = voters, date.fromisoformat(block["as_of"]), block["source"]


def load_places(db) -> None:
    """The city pins (extract_territory_places): the U.S. rule of a state's most populous places and its capital. The ids are this loader's own (the places are not in the Census file the
    states' pins come from): the territory's FIPS, a 'T', and the place's rank in the file."""
    data = read("places.json")
    for state_fips, places in data["places"].items():
        db.query(Place).filter(Place.state_fips == state_fips).delete()
        capital = data["capitals"].get(state_fips)
        for index, place in enumerate(places):
            db.add(Place(fips=f"{state_fips}T{index:04d}", state_fips=state_fips, name=place["name"], lat=place["lat"], lon=place["lon"], population=place["population"],
                         is_capital=place["name"] == capital))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    db = SessionLocal()
    try:
        load_states(db)
        load_counties(db)
        load_guam(db)
        load_usvi(db)
        load_cnmi(db)
        load_2028(db)
        load_registration(db)
        load_places(db)
        if args.dry_run:
            db.rollback()
            print("dry run: rolled back")
        else:
            db.commit()
            print("loaded")
    finally:
        db.close()


if __name__ == "__main__":
    main()
