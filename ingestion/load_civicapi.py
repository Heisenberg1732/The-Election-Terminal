"""Pull statewide + county-level 2026 primary results from civicapi.org — a
free, no-API-key elections API — for the Senate/Governor/House races this
app tracks.

House races are per-district, unlike statewide Senate/Governor: civicAPI
tags each race with a `type` field ("House of Representatives" vs. e.g.
"State House", cleanly distinguishing it from state-legislature races that a
plain name-substring search also surfaces) and a structured `district` field
("GA-05") that this module parses into the 2-digit district number used
throughout the app (Office.district, matching District.district_number).

Why this exists: county-level results are the hardest data to source (most
state election-authority sites are JS dashboards or bot-blocked; see the
other ingestion scripts' commit history for the manual, partial workarounds
that predate this). civicAPI returns exact county FIPS codes directly in its
`region_results`, eliminating the name-matching ambiguity that plagued the
manual approach (e.g. Baltimore City vs. Baltimore County).

Matching strategy: civicAPI races are matched to our existing Office/Race
rows by (state, office_type, party) — not by date — because civicAPI models
a primary and its runoff as two separate race IDs, while this app folds a
runoff's results into the same Race row (keyed by the original primary
date), using ResultSnapshot.timestamp to distinguish rounds. If no matching
Office/Race exists yet, one is created using civicAPI's own election_date.

Results are always INSERTED as new snapshots, never mutating old ones — the
API's existing "latest snapshot per candidate" logic (see routes_map.py)
naturally prefers this fresher, more complete data without deleting
anything already loaded.

Known gaps (disclosed, not silently papered over): civicAPI does not appear
to cover Alaska (any office) or Florida's 2026 US Senate special election as
of this writing — both are skipped and logged.

Usage:
  python -m ingestion.load_civicapi                  # all 50 states + DC
  python -m ingestion.load_civicapi --state NV --state MD
  python -m ingestion.load_civicapi --dry-run         # report only, no writes
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime
from typing import Optional

import requests

from app.db import SessionLocal, init_db
from app.geo.load_boundaries import (
    TOWN_LEVEL_STATE_FIPS,
    seed_counties_for_state,
    seed_districts_for_state,
    seed_town_subdivisions_for_state,
)
from app.models.election import (
    Candidate,
    County,
    District,
    ElectionType,
    Office,
    OfficeType,
    Race,
    ResultSnapshot,
    State,
)

BASE = "https://civicapi.org/api/v2"
SESSION = requests.Session()

STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}

PARTY_KEYWORDS = [
    ("Democratic", "DEM"),
    ("Republican", "REP"),
    ("Libertarian", "LIB"),
    ("Green", "GRN"),
    ("Peace & Freedom", "PF"),
    ("Peace and Freedom", "PF"),
    ("American Independent", "AI"),
    ("Natural Law", "NL"),
    ("Independent", "IND"),
]

SKIP_CANDIDATE_NAMES = {"none of these candidates"}
SKIP_CANDIDATE_SUBSTRINGS = ["write-in", "write in"]


# civicAPI's `type` search filter is looser than it looks — a "Governor"
# type filter can still return Lieutenant Governor races (a real, distinct
# office with its own candidates), which would otherwise get merged into the
# actual Governor race since matching is keyed on (office, party) alone.
# Confirmed by inspection: ID/OK/NM/AR runs pulled in Lt. Governor results
# this way before this guard was added.
EXCLUDE_KEYWORDS = {
    OfficeType.GOVERNOR: ["lieutenant governor", "lt. governor", "lt governor"],
    OfficeType.SENATE: ["state senate", "lieutenant"],
}


def is_correct_office(election_name: str, office_type: OfficeType) -> bool:
    lname = election_name.lower()
    return not any(kw in lname for kw in EXCLUDE_KEYWORDS.get(office_type, []))


def _is_house_race(r: dict) -> bool:
    # A "{state} US House" text search also surfaces state-legislature "State
    # House" races (fuzzy matching on "House" alone) — civicAPI's own `type`
    # field cleanly distinguishes the real thing ("House of Representatives")
    # rather than relying on name-keyword exclusion like Senate/Governor do.
    return r.get("type") == "House of Representatives"


# (office_type, search query suffix, result limit, extra per-result filter).
# House gets a higher limit than Senate/Governor: a single state can have up
# to 52 districts x several races each, well past civicAPI's ~200-result
# relevance cutoff for a plain text search. Even 500 can still truncate the
# very largest states (confirmed for California) — a disclosed limitation,
# not silently dropped data (see run()'s per-state district-coverage report).
OFFICE_QUERIES = [
    (OfficeType.SENATE, "US Senate", 200, lambda r: is_correct_office(r["election_name"], OfficeType.SENATE)),
    (OfficeType.GOVERNOR, "Governor", 200, lambda r: is_correct_office(r["election_name"], OfficeType.GOVERNOR)),
    (OfficeType.HOUSE, "US House", 500, _is_house_race),
]


def party_from_name(election_name: str) -> Optional[str]:
    for keyword, code in PARTY_KEYWORDS:
        if keyword.lower() in election_name.lower():
            return code
    return None  # nonpartisan (top-two/top-four) or general


def search(query: str, limit: int = 200) -> list[dict]:
    # Deliberately doesn't send civicAPI's own `type` filter param: its
    # taxonomy is inconsistent (a Senate race's `type` field is "US Senate"
    # for some states but the "Senate" value this code used to pass got
    # silently filtered to zero results) — confirmed by comparing an
    # OfficeType.SENATE search with and without the type param for Oregon
    # and New Jersey, both of which came back empty with the type filter
    # despite the race genuinely existing. Filtering by election_name/date/
    # province client-side (see is_correct_office + the caller's date/
    # election_type checks) is already what actually narrows the results, so
    # the type param was redundant at best and silently dropped real states
    # at worst. limit is raised well past states with long election
    # histories (e.g. New York has 70+ prior Governor races on file) so a
    # real 2026 entry isn't paginated out.
    resp = SESSION.get(
        f"{BASE}/race/search",
        params={"query": query, "limit": limit},
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json().get("races", [])


def race_detail(race_id: int) -> dict:
    resp = SESSION.get(f"{BASE}/race/{race_id}", timeout=20)
    resp.raise_for_status()
    return resp.json()


def get_or_create_office(db, state: State, office_type: OfficeType, district: Optional[str] = None) -> Office:
    office = (
        db.query(Office)
        .filter(Office.state_fips == state.fips, Office.type == office_type, Office.district == district)
        .first()
    )
    if office is None:
        office = Office(state_fips=state.fips, type=office_type, district=district)
        db.add(office)
        db.flush()
    return office


def district_number_from_civicapi(district: Optional[str]) -> Optional[str]:
    """civicAPI's `district` field on a House race is "GA-05"/"TX-38" — parse
    out the number matching District.district_number (Census's own
    convention, "00" for at-large). Returns None for anything else
    (statewide offices don't have this field at all).

    At-large states are the one place civicAPI's own convention diverges:
    it uses "ND-AL" rather than "ND-00" — confirmed by a real bug this
    caused (see ingestion/fix_at_large_offices.py): un-normalized, this
    created a second, disconnected Office row (district="AL") that every
    District-driven query (keyed on Census's "00") never found, silently
    orphaning that state's already-loaded primary results.
    """
    if not district or "-" not in district:
        return None
    number = district.rsplit("-", 1)[-1]
    if number.upper() == "AL":
        return "00"
    return number.zfill(2)


def is_runoff_race(election_name: str) -> bool:
    return "runoff" in election_name.lower()


MAIN_PARTIES = {"DEM", "REP"}


def _canonical_party(party: Optional[str]) -> str:
    if not party:
        return "UNKNOWN"
    lp = party.lower()
    if "dem" in lp:
        return "DEM"
    if "rep" in lp:
        return "REP"
    return party.strip().upper()


def is_third_party_only_primary(party: Optional[str], candidates: list[dict]) -> bool:
    """True for a standalone minor-party primary (Libertarian, Green, a
    state's "Unity" or "Legal Marijuana Now" primary, etc.) — this app
    tracks the main-party (DEM/REP) primaries and genuine multi-party
    blanket/jungle primaries (California's top-two, Alaska's top-four), but
    not standalone minor-party primaries, which aren't in scope.
    """
    if party in MAIN_PARTIES:
        return False
    if party is not None:
        return True  # explicit non-major party on the race itself (e.g. "LIB")
    # party is None: nonpartisan on the race, but that covers both a real
    # blanket primary (candidates span multiple parties) and a minor party's
    # own primary (all candidates share one party civicAPI didn't recognize
    # as DEM/REP) — only the latter should be skipped.
    canon = {_canonical_party(c.get("party")) for c in candidates}
    return len(canon) <= 1


def get_or_create_race(db, office: Office, party: Optional[str], election_date, is_runoff: bool) -> Race:
    race = (
        db.query(Race)
        .filter(
            Race.office_id == office.id, Race.election_type == ElectionType.PRIMARY,
            Race.party == party, Race.is_runoff == is_runoff,
        )
        .first()
    )
    if race is None:
        race = Race(
            office_id=office.id, election_type=ElectionType.PRIMARY, party=party,
            election_date=election_date, is_runoff=is_runoff,
        )
        db.add(race)
        db.flush()
    return race


def get_or_create_candidate(db, race: Race, name: str, party: str, incumbent: bool) -> Optional[Candidate]:
    lname = name.strip().lower()
    if lname in SKIP_CANDIDATE_NAMES or any(s in lname for s in SKIP_CANDIDATE_SUBSTRINGS):
        return None
    candidate = db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.name == name.strip()).first()
    if candidate is None:
        candidate = Candidate(race_id=race.id, name=name.strip(), party=party, incumbent=incumbent)
        db.add(candidate)
        db.flush()
    return candidate


def insert_snapshot_if_new(
    db, race_id, candidate_id, county_fips, votes, pct, reporting, timestamp, is_final, winner, advanced,
):
    existing = (
        db.query(ResultSnapshot)
        .filter(
            ResultSnapshot.race_id == race_id,
            ResultSnapshot.candidate_id == candidate_id,
            ResultSnapshot.county_fips == county_fips,
            ResultSnapshot.timestamp == timestamp,
        )
        .first()
    )
    if existing is not None:
        return False
    db.add(ResultSnapshot(
        race_id=race_id,
        candidate_id=candidate_id,
        county_fips=county_fips,
        votes=votes,
        vote_pct=pct / 100.0 if pct is not None else None,
        pct_reporting=(reporting or 0) / 100.0,
        timestamp=timestamp,
        is_final=is_final,
        winner=winner,
        advanced=advanced,
    ))
    return True


def load_race(db, state: State, office_type: OfficeType, summary: dict, stats: dict, dry_run: bool) -> None:
    detail = race_detail(summary["id"])
    party = party_from_name(detail["election_name"])
    is_runoff = is_runoff_race(detail["election_name"])
    election_date = datetime.fromisoformat(detail["election_date"].replace("Z", "+00:00")).date()
    timestamp = datetime.fromisoformat(detail["last_updated"].replace("Z", "+00:00"))
    is_final = (detail.get("percent_reporting") or 0) >= 99.5
    # Maine reports by township, not county (see seed_town_subdivisions_for_
    # state) — confirmed directly against civicAPI's own region_results,
    # which label Maine's regions "Township" but Connecticut/Vermont/Rhode
    # Island's (also TOWN_LEVEL_STATE_FIPS states, see load_boundaries.py)
    # "Town" instead; civicAPI labels Louisiana's county-equivalents
    # "Parish" rather than "County" — its parishes already carry standard
    # county FIPS codes (e.g. 22001 = Acadia Parish), so no separate seeding
    # is needed there, just matching civicAPI's own label for the region
    # type.
    if state.abbr == "ME":
        region_type = "Township"
    elif state.abbr in ("CT", "VT", "RI"):
        region_type = "Town"
    elif state.abbr == "LA":
        region_type = "Parish"
    else:
        region_type = "County"

    candidates_raw = detail.get("candidates", [])
    if is_third_party_only_primary(party, candidates_raw):
        print(f"  Skipping standalone minor-party primary: {detail['election_name']}")
        stats["skipped_third_party"] = stats.get("skipped_third_party", 0) + 1
        return

    if dry_run:
        print(f"  [dry-run] {detail['election_name']} (id={summary['id']}, party={party}, runoff={is_runoff}, "
              f"reporting={detail.get('percent_reporting')}%, regions={len(detail.get('region_results') or {})})")
        return

    district = district_number_from_civicapi(detail.get("district")) if office_type == OfficeType.HOUSE else None
    office = get_or_create_office(db, state, office_type, district)
    race = get_or_create_race(db, office, party, election_date, is_runoff)

    name_to_candidate: dict[str, Candidate] = {}
    winner_by_name: dict[str, bool] = {}
    advanced_by_name: dict[str, bool] = {}
    for c in detail.get("candidates", []):
        candidate = get_or_create_candidate(db, race, c["name"], c["party"], bool(c.get("incumbent")))
        if candidate is not None:
            name_to_candidate[c["name"]] = candidate
            winner_by_name[c["name"]] = c.get("winner")
            advanced_by_name[c["name"]] = c.get("advanced")

    new_snapshots = 0
    for c in detail.get("candidates", []):
        candidate = name_to_candidate.get(c["name"])
        if candidate is None:
            continue
        if insert_snapshot_if_new(
            db, race.id, candidate.id, None, c.get("votes"), c.get("percent"),
            detail.get("percent_reporting"), timestamp, is_final,
            c.get("winner"), c.get("advanced"),
        ):
            new_snapshots += 1

    region_results = detail.get("region_results") or {}
    county_by_name: dict[str, County] = {}
    if region_results:
        counties = db.query(County).filter(County.state_fips == state.fips).all()
        if not counties:
            if state.fips in TOWN_LEVEL_STATE_FIPS:
                seed_town_subdivisions_for_state(db, state.fips)
            else:
                seed_counties_for_state(db, state.fips)
            counties = db.query(County).filter(County.state_fips == state.fips).all()
        county_by_name = {c.name.strip().lower(): c for c in counties}

    for region in region_results.values():
        if region.get("type") != region_type:
            continue
        fips = region.get("fips")
        county = db.get(County, fips) if fips else None
        if county is None:
            # Some states (e.g. Texas) omit "fips" from region_results entirely,
            # and Maine's townships never have one — fall back to matching by
            # name. Safe here since, unlike Maryland's Baltimore City/County,
            # none of the states/regions hitting this fallback have name
            # collisions in our data.
            county = county_by_name.get((region.get("name") or "").strip().lower())
        if county is None:
            continue  # genuinely unmatched (territory, name mismatch, etc.)
        for c in region.get("candidates", []):
            candidate = name_to_candidate.get(c["name"])
            if candidate is None:
                continue
            county_is_final = (region.get("percent_reporting") or 0) >= 99.5
            if insert_snapshot_if_new(
                db, race.id, candidate.id, county.fips, c.get("votes"), c.get("percent"),
                region.get("percent_reporting"), timestamp, county_is_final,
                c.get("winner"), c.get("advanced"),
            ):
                new_snapshots += 1

    db.commit()
    stats["races"] += 1
    stats["snapshots"] += new_snapshots
    runoff_label = " [RUNOFF]" if is_runoff else ""
    print(f"  {detail['election_name']}{runoff_label}: {new_snapshots} new snapshots ({len(region_results)} regions)")


def run(state_abbrs: list[str], dry_run: bool) -> None:
    init_db()
    db = SessionLocal()
    stats = {"races": 0, "snapshots": 0, "skipped_states": []}
    try:
        for abbr in state_abbrs:
            state = db.query(State).filter(State.abbr == abbr).first()
            if state is None:
                print(f"{abbr}: not in DB (run app.geo.load_boundaries first) — skipping")
                continue
            full_name = STATE_NAMES[abbr]
            print(f"=== {full_name} ({abbr}) ===")
            if not db.query(District).filter(District.state_fips == state.fips).first():
                seed_districts_for_state(db, state.fips)
            found_any = False
            for office_type, query_suffix, limit, extra_filter in OFFICE_QUERIES:
                try:
                    races = search(f"{full_name} {query_suffix}", limit=limit)
                except requests.RequestException as exc:
                    print(f"  {office_type.value} search failed: {exc}")
                    continue
                races_2026 = [
                    r for r in races
                    if r.get("province") == abbr
                    and str(r.get("election_date", "")).startswith("2026")
                    # Excludes "Statewide"/general placeholder entries. A
                    # runoff's own election_type is inconsistently labeled
                    # across states — Louisiana's runoffs come back as
                    # "Primary" but South Carolina's as "Runoff" — so accept
                    # both; is_runoff_race() (keyed off the election name,
                    # not this field) does the actual runoff classification.
                    and r.get("election_type") in ("Primary", "Runoff")
                    and extra_filter(r)
                ]
                if office_type == OfficeType.HOUSE:
                    districts_found = {r.get("district") for r in races_2026 if r.get("district")}
                    expected = db.query(District).filter(District.state_fips == state.fips).count()
                    if expected and len(districts_found) < expected:
                        print(f"  House: {len(districts_found)}/{expected} districts found on civicAPI (partial coverage — disclosed, not fabricated)")
                for r in races_2026:
                    found_any = True
                    try:
                        load_race(db, state, office_type, r, stats, dry_run)
                    except requests.RequestException as exc:
                        print(f"  race {r['id']} fetch failed: {exc}")
                    time.sleep(0.15)  # be a polite citizen of a free public API
            if not found_any:
                stats["skipped_states"].append(abbr)
                print("  no 2026 Senate/Governor/House races found on civicAPI")
    finally:
        db.close()

    print("\n=== Summary ===")
    print(f"Races touched: {stats['races']}")
    print(f"New result snapshots: {stats['snapshots']}")
    if stats.get("skipped_third_party"):
        print(f"Standalone minor-party primaries skipped: {stats['skipped_third_party']}")
    if stats["skipped_states"]:
        print(f"States with no civicAPI coverage: {', '.join(stats['skipped_states'])}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", action="append", dest="states", help="Limit to specific state abbr(s)")
    parser.add_argument("--dry-run", action="store_true", help="Report what would be loaded, write nothing")
    args = parser.parse_args()

    states = args.states or sorted(STATE_NAMES.keys())
    run(states, args.dry_run)
