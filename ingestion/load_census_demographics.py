"""Real county-level demographic data from the US Census Bureau's American
Community Survey (ACS) 5-Year Estimates — backs the Demographic Maps'
"Ethnic Maps", "Age Maps", and "Socioeconomic Maps" (see CountyEthnicity/
CountyAgeDistribution/CountySocioeconomic in app/models/election.py).

Sourced from the ACS "table-based Summary File" flat data at
www2.census.gov (https://www2.census.gov/programs-surveys/acs/summary_file/{VINTAGE_YEAR}/table-based-SF/)
— a real, free, no-signup, no-API-key nationwide download. This is
deliberately NOT api.census.gov's own /data/{year}/acs/acs5 query
endpoint: confirmed live (302 redirect to missing_key.html, with an
X-DataWebAPI-KeyError response header) that endpoint now requires a
signed-up API key for an actual data query, across every vintage tried —
so this app uses the same static-flat-file distribution model
app/geo/load_boundaries.py already uses for TIGER boundaries (same
www2.census.gov host, no key), just for ACS estimates instead of
geometry.

Real ACS detail tables, each published as ONE single file covering every
US geography level at once (nation down to block group) — filtered here
to just the rows this app actually wants, via the real GEO_ID ->
TL_GEO_ID crosswalk in this vintage's own Geos<year>5YR.txt reference
file (TL_GEO_ID is already this app's own County.fips convention: a plain
5-digit county FIPS, or a 10-digit Maine-style COUSUB GEOID for a
TOWN_LEVEL_STATE_FIPS state — no reformatting needed):
  - B03002 "Hispanic or Latino Origin by Race" -> CountyEthnicity total-population columns
  - B01001 "Sex by Age" (every race) -> CountyEthnicity.total_voting_age_population
    AND CountyAgeDistribution's five age-bracket columns (see
    _age_bracket_sums) -- one real download serves both, since VAP and
    the age-bracket breakdown are just different real slices of the exact
    same table's own line items.
  - B01001B/C/D/E/F/G/H/I "Sex by Age" (one race-iteration table per
    group) -> CountyEthnicity's own *_vap columns. Demographic Maps'
    Ethnic Maps shows these voting-age figures, not the total-population
    ones -- see CountyEthnicity's own docstring for why (real age
    distribution varies by group; never derived by scaling the total).
  - B19013 "Median Household Income" -> CountySocioeconomic.median_household_income
  - B17001 "Poverty Status by Sex by Age" -> CountySocioeconomic poverty fields
  - B15003 "Educational Attainment for the Population 25 Years and Over" -> CountySocioeconomic education fields
  - B23025 "Employment Status for the Population 16 Years and Over" -> CountySocioeconomic employment fields

A cell published as -666666666 is a real Census data-quality suppression
(the sample was too small to estimate reliably for that geography) — see
_int_or_none — never treated as a real zero or silently dropped to 0.

County rows aren't guaranteed to already exist for every state (they're
normally seeded lazily, per-state, on first map view — see
app/geo/load_boundaries.py's seed_counties_for_state/
seed_town_subdivisions_for_state and their call sites in routes_map.py).
This script seeds every state up front so every real county this app
already knows how to geometrically render also gets a real demographic
row attached, rather than silently skipping a state nobody has clicked
into yet.
"""
from __future__ import annotations

import argparse

import requests
from sqlalchemy.orm import Session

from app.db import SessionLocal, init_db
from app.geo.load_boundaries import (
    TOWN_LEVEL_STATE_FIPS,
    seed_counties_for_state,
    seed_town_subdivisions_for_state,
)
from app.models.election import County, CountyAgeDistribution, CountyEducation, CountyEthnicity, CountySocioeconomic, State

VINTAGE_YEAR = 2024
VINTAGE_LABEL = "2020-2024"
_BASE_URL = f"https://www2.census.gov/programs-surveys/acs/summary_file/{VINTAGE_YEAR}/table-based-SF"
_GEOS_URL = f"{_BASE_URL}/documentation/Geos{VINTAGE_YEAR}5YR.txt"
SOURCE_URL = f"{_BASE_URL}/data/5YRData/"

# The real suppression sentinel the Census Bureau publishes in place of an
# estimate too small/unreliable to release for that geography (see the
# table-based Summary File's own README) — distinct from a real 0.
_SUPPRESSED = -666666666
DC_STATE_FIPS = "11"


def _table_url(table: str) -> str:
    return f"{_BASE_URL}/data/5YRData/acsdt5y{VINTAGE_YEAR}-{table.lower()}.dat"


def _int_or_none(raw: str) -> int | None:
    raw = raw.strip()
    if not raw or raw == ".":
        return None
    value = int(raw)
    return None if value == _SUPPRESSED else value


def fetch_county_geo_ids(town_level_state_fips: set[str]) -> dict[str, str]:
    """Real GEO_ID -> County.fips crosswalk for every county (SUMLEVEL 050)
    nationwide, plus every county-subdivision (SUMLEVEL 060) in a
    TOWN_LEVEL_STATE_FIPS state — straight from this vintage's own real
    Census geography reference file, never guessed or pattern-matched from
    the GEO_ID string itself.
    """
    resp = requests.get(_GEOS_URL, stream=True, timeout=120)
    resp.raise_for_status()
    geo_id_to_fips: dict[str, str] = {}
    header: list[str] | None = None
    idx_sumlevel = idx_state = idx_geo_id = idx_tl_geo_id = -1
    for raw_bytes in resp.iter_lines():
        if not raw_bytes:
            continue
        raw_line = raw_bytes.decode("utf-8-sig", errors="replace")
        if header is None:
            header = raw_line.split("|")
            idx_sumlevel = header.index("SUMLEVEL")
            idx_state = header.index("STATE")
            idx_geo_id = header.index("GEO_ID")
            idx_tl_geo_id = header.index("TL_GEO_ID")
            continue
        fields = raw_line.split("|")
        sumlevel = fields[idx_sumlevel]
        if sumlevel == "050":
            if fields[idx_state] == DC_STATE_FIPS:
                continue  # the District's one county is replaced by its 8 wards (state legislative districts, below)
            geo_id_to_fips[fields[idx_geo_id]] = fields[idx_tl_geo_id]
        elif sumlevel == "610" and fields[idx_state] == DC_STATE_FIPS:
            # DC's 8 wards are its state legislative districts (upper chamber); the Census publishes the same ACS
            # tables for them, and their TL_GEO_ID (11001-11008) is this app's own ward fips.
            geo_id_to_fips[fields[idx_geo_id]] = fields[idx_tl_geo_id]
        elif sumlevel == "060" and fields[idx_state] in town_level_state_fips:
            geo_id_to_fips[fields[idx_geo_id]] = fields[idx_tl_geo_id]
    return geo_id_to_fips


def _read_table_values(table: str, wanted_geo_ids: set[str]) -> dict[str, list[int | None]]:
    """GEO_ID -> ordered list of every real "Estimate" column's value for
    this table (index 0 is the table's line 001, index 1 is line 002, ...),
    restricted to the real county/town GEO_IDs this app actually wants —
    keeps memory bounded despite the source file covering the whole
    country down to the block-group level in one download.
    """
    resp = requests.get(_table_url(table), stream=True, timeout=300)
    resp.raise_for_status()
    values: dict[str, list[int | None]] = {}
    header: list[str] | None = None
    estimate_idxs: list[int] = []
    prefix = f"{table.upper()}_E"
    for raw_bytes in resp.iter_lines():
        if not raw_bytes:
            continue
        raw_line = raw_bytes.decode("utf-8-sig", errors="replace")
        if header is None:
            header = raw_line.split("|")
            estimate_idxs = [i for i, col in enumerate(header) if col.startswith(prefix)]
            continue
        geo_id, _, _rest = raw_line.partition("|")
        if geo_id not in wanted_geo_ids:
            continue
        fields = raw_line.split("|")
        values[geo_id] = [_int_or_none(fields[i]) for i in estimate_idxs]
    return values


def _line(values: list[int | None] | None, n: int) -> int | None:
    """1-indexed line number, matching the Census table shell's own line
    numbering (line 001 is index 0, etc.) — reads far more directly against
    the real table documentation than a 0-indexed lookup would."""
    if values is None or n - 1 >= len(values):
        return None
    return values[n - 1]


def _sum_or_none(*parts: int | None) -> int | None:
    present = [p for p in parts if p is not None]
    return sum(present) if present else None


def _sum_required(*parts: int | None) -> int | None:
    """All-or-nothing sum -- unlike _sum_or_none (for combining independent
    optional buckets, where a missing one just means "nothing there to
    add"), this is for a SUBTRACTION step (total minus an age band) where
    a suppressed component must NOT be silently treated as zero -- that
    would understate the age band being subtracted and so overstate the
    voting-age population _voting_age_population computes from it."""
    total = 0
    for p in parts:
        if p is None:
            return None
        total += p
    return total


def _voting_age_population(values: list[int | None] | None, female_under_18_line: int) -> int | None:
    """Real voting-age (18 and older) population from a Census "Sex by
    Age" table (B01001 or one of its race-iteration variants
    B01001B/C/D/E/F/G/H/I) -- total minus the four real under-18 age bins
    in both the Male and Female sections (Under 5/5 to 9/10 to 14/15 to
    17), never a fabricated split. female_under_18_line differs by table
    shape: 27 for the base B01001 (49 lines, finer age bins), 18 for
    every race-iteration table (31 lines, coarser bins) -- both confirmed
    against each table's own real published variable list before writing
    this, not assumed to match.
    """
    if values is None:
        return None
    total = _line(values, 1)
    male_under_18 = _sum_required(_line(values, 3), _line(values, 4), _line(values, 5), _line(values, 6))
    female_under_18 = _sum_required(*(_line(values, female_under_18_line + i) for i in range(4)))
    under_18 = _sum_required(male_under_18, female_under_18)
    if total is None or under_18 is None:
        return None
    return total - under_18


def _age_bracket_sums(values: list[int | None] | None) -> dict[str, int | None] | None:
    """CountyAgeDistribution's four real age brackets straight from the
    base B01001 "Sex by Age" table's own 49 real lines (Male: lines 3-25
    across 23 age bins; Female: lines 27-49, the exact same 23 bins) --
    each is a real, disclosed-suppression-aware sum of the lines that
    fall in it (see _sum_required -- a suppressed line anywhere in a
    bracket makes that whole bracket None rather than silently
    undercounting it). Deliberately doesn't also return the under-18
    lines as a bracket of its own -- see CountyAgeDistribution's own
    docstring -- so these four don't sum to the table's own total.
    """
    if values is None:
        return None
    return {
        "age_18_29": _sum_required(_line(values, 7), _line(values, 8), _line(values, 9), _line(values, 10), _line(values, 11),
                                    _line(values, 31), _line(values, 32), _line(values, 33), _line(values, 34), _line(values, 35)),
        "age_30_44": _sum_required(_line(values, 12), _line(values, 13), _line(values, 14),
                                    _line(values, 36), _line(values, 37), _line(values, 38)),
        "age_45_64": _sum_required(_line(values, 15), _line(values, 16), _line(values, 17), _line(values, 18), _line(values, 19),
                                    _line(values, 39), _line(values, 40), _line(values, 41), _line(values, 42), _line(values, 43)),
        "age_65_plus": _sum_required(_line(values, 20), _line(values, 21), _line(values, 22), _line(values, 23), _line(values, 24), _line(values, 25),
                                      _line(values, 44), _line(values, 45), _line(values, 46), _line(values, 47), _line(values, 48), _line(values, 49)),
    }


def _education_levels(values: list[int | None] | None) -> dict[str, int | None] | None:
    """CountyEducation's columns from table B15003's 25 real lines (line 1 is the
    population 25 and over, 2 no schooling, 3-12 nursery to 8th grade, 13-16 9th to
    12th grade without a diploma, 17 diploma, 18 GED, 19-20 some college, 21
    associate, 22 bachelor's, 23 master's, 24 professional school, 25 doctorate).
    A group with any suppressed line is None, not a partial sum."""
    if values is None:
        return None
    return {
        "population_25_plus": _line(values, 1),
        "no_schooling": _line(values, 2),
        "grade_school": _sum_required(*(_line(values, n) for n in range(3, 13))),
        "some_high_school": _sum_required(*(_line(values, n) for n in range(13, 17))),
        "high_school_diploma": _sum_required(_line(values, 17), _line(values, 18)),
        "some_college": _sum_required(_line(values, 19), _line(values, 20)),
        "associate": _line(values, 21),
        "bachelors": _line(values, 22),
        "masters": _line(values, 23),
        "professional": _line(values, 24),
        "doctorate": _line(values, 25),
    }


def _store_education(db: Session, county_fips: str, values: list[int | None] | None) -> bool:
    levels = _education_levels(values)
    if levels is None or levels["population_25_plus"] is None:
        return False
    row = db.get(CountyEducation, county_fips)
    if row is None:
        row = CountyEducation(county_fips=county_fips)
        db.add(row)
    for column, count in levels.items():
        setattr(row, column, count)
    row.vintage = VINTAGE_LABEL
    row.source_url = SOURCE_URL
    return True


def load_education_only(db: Session) -> int:
    """Only table B15003 -> CountyEducation, for a database whose other
    demographic tables are already loaded. Returns the number of counties."""
    seed_all_states(db)
    geo_id_to_fips = fetch_county_geo_ids(TOWN_LEVEL_STATE_FIPS)
    education = _read_table_values("B15003", set(geo_id_to_fips))
    known_fips = {c.fips for c in db.query(County.fips).all()}
    n = 0
    for geo_id, county_fips in geo_id_to_fips.items():
        if county_fips in known_fips and _store_education(db, county_fips, education.get(geo_id)):
            n += 1
    db.commit()
    return n


def seed_all_states(db: Session) -> None:
    for state in db.query(State).all():
        has_counties = db.query(County).filter(County.state_fips == state.fips).first() is not None
        if has_counties:
            continue
        if state.fips in TOWN_LEVEL_STATE_FIPS:
            seed_town_subdivisions_for_state(db, state.fips)
        else:
            seed_counties_for_state(db, state.fips)


def load_all(db: Session, only_state_fips: str | None = None) -> tuple[int, int, int]:
    """Fetches every real table this module needs and upserts
    CountyEthnicity/CountyAgeDistribution/CountySocioeconomic for every
    county this app has a real County row for. Returns (n_ethnicity_rows,
    n_age_rows, n_socioeconomic_rows)."""
    seed_all_states(db)

    geo_id_to_fips = fetch_county_geo_ids(TOWN_LEVEL_STATE_FIPS)
    if only_state_fips:
        geo_id_to_fips = {g: f for g, f in geo_id_to_fips.items() if f.startswith(only_state_fips)}
    wanted_geo_ids = set(geo_id_to_fips)

    race = _read_table_values("B03002", wanted_geo_ids)
    income = _read_table_values("B19013", wanted_geo_ids)
    poverty = _read_table_values("B17001", wanted_geo_ids)
    education = _read_table_values("B15003", wanted_geo_ids)
    employment = _read_table_values("B23025", wanted_geo_ids)
    age_total = _read_table_values("B01001", wanted_geo_ids)
    age_white_nh = _read_table_values("B01001H", wanted_geo_ids)
    age_black = _read_table_values("B01001B", wanted_geo_ids)
    age_hispanic = _read_table_values("B01001I", wanted_geo_ids)
    age_asian = _read_table_values("B01001D", wanted_geo_ids)
    age_aian = _read_table_values("B01001C", wanted_geo_ids)
    age_nhpi = _read_table_values("B01001E", wanted_geo_ids)
    age_two_or_more = _read_table_values("B01001G", wanted_geo_ids)
    age_other = _read_table_values("B01001F", wanted_geo_ids)

    known_fips = {c.fips for c in db.query(County.fips).all()}

    n_ethnicity = n_age = n_socioeconomic = 0
    for geo_id, county_fips in geo_id_to_fips.items():
        if county_fips not in known_fips:
            continue

        race_row = race.get(geo_id)
        total_population = _line(race_row, 1)
        if total_population is not None:
            eth = db.get(CountyEthnicity, county_fips)
            if eth is None:
                eth = CountyEthnicity(county_fips=county_fips)
                db.add(eth)
            eth.total_population = total_population
            eth.white_alone = _line(race_row, 3)
            eth.black_alone = _line(race_row, 4)
            eth.american_indian_alaska_native_alone = _line(race_row, 5)
            eth.asian_alone = _line(race_row, 6)
            eth.native_hawaiian_pacific_islander_alone = _line(race_row, 7)
            eth.two_or_more_or_other = _sum_or_none(_line(race_row, 8), _line(race_row, 9))
            eth.hispanic_latino = _line(race_row, 12)
            eth.total_voting_age_population = _voting_age_population(age_total.get(geo_id), 27)
            eth.white_alone_vap = _voting_age_population(age_white_nh.get(geo_id), 18)
            eth.black_alone_vap = _voting_age_population(age_black.get(geo_id), 18)
            eth.hispanic_latino_vap = _voting_age_population(age_hispanic.get(geo_id), 18)
            eth.asian_alone_vap = _voting_age_population(age_asian.get(geo_id), 18)
            eth.american_indian_alaska_native_alone_vap = _voting_age_population(age_aian.get(geo_id), 18)
            eth.native_hawaiian_pacific_islander_alone_vap = _voting_age_population(age_nhpi.get(geo_id), 18)
            eth.two_or_more_or_other_vap = _sum_or_none(
                _voting_age_population(age_two_or_more.get(geo_id), 18),
                _voting_age_population(age_other.get(geo_id), 18),
            )
            eth.vintage = VINTAGE_LABEL
            eth.source_url = SOURCE_URL
            n_ethnicity += 1

        age_brackets = _age_bracket_sums(age_total.get(geo_id))
        if age_brackets is not None and total_population is not None:
            age_dist = db.get(CountyAgeDistribution, county_fips)
            if age_dist is None:
                age_dist = CountyAgeDistribution(county_fips=county_fips)
                db.add(age_dist)
            age_dist.total_population = total_population
            age_dist.age_18_29 = age_brackets["age_18_29"]
            age_dist.age_30_44 = age_brackets["age_30_44"]
            age_dist.age_45_64 = age_brackets["age_45_64"]
            age_dist.age_65_plus = age_brackets["age_65_plus"]
            age_dist.vintage = VINTAGE_LABEL
            age_dist.source_url = SOURCE_URL
            n_age += 1

        income_row = income.get(geo_id)
        poverty_row = poverty.get(geo_id)
        education_row = education.get(geo_id)
        employment_row = employment.get(geo_id)
        if any(r is not None for r in (income_row, poverty_row, education_row, employment_row)):
            soc = db.get(CountySocioeconomic, county_fips)
            if soc is None:
                soc = CountySocioeconomic(county_fips=county_fips)
                db.add(soc)
            soc.median_household_income = _line(income_row, 1)
            soc.poverty_universe = _line(poverty_row, 1)
            soc.below_poverty = _line(poverty_row, 2)
            soc.population_25_plus = _line(education_row, 1)
            soc.bachelors_or_higher = _sum_or_none(
                _line(education_row, 22), _line(education_row, 23),
                _line(education_row, 24), _line(education_row, 25),
            )
            soc.civilian_labor_force = _line(employment_row, 3)
            soc.unemployed = _line(employment_row, 5)
            soc.vintage = VINTAGE_LABEL
            soc.source_url = SOURCE_URL
            n_socioeconomic += 1

        _store_education(db, county_fips, education_row)

    db.commit()
    return n_ethnicity, n_age, n_socioeconomic


def use_vintage(year: int) -> None:
    """Points the loader at another year's 5-year estimates (app/services/registration_updater.py, when a newer set is published)."""
    global VINTAGE_YEAR, VINTAGE_LABEL, _BASE_URL, _GEOS_URL, SOURCE_URL
    VINTAGE_YEAR, VINTAGE_LABEL = year, f"{year - 4}-{year}"
    _BASE_URL = f"https://www2.census.gov/programs-surveys/acs/summary_file/{year}/table-based-SF"
    _GEOS_URL = f"{_BASE_URL}/documentation/Geos{year}5YR.txt"
    SOURCE_URL = f"{_BASE_URL}/data/5YRData/"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--education-only", action="store_true", help="load just table B15003 (Education Maps)")
    parser.add_argument("--dc-wards", action="store_true", help="reload only the District of Columbia (its 8 wards)")
    parser.add_argument("--vintage", type=int, help=f"the last survey year of the 5-year estimates (default {VINTAGE_YEAR})")
    args = parser.parse_args()
    if args.vintage:
        use_vintage(args.vintage)
    init_db()
    db = SessionLocal()
    try:
        if args.dc_wards:
            n_eth, n_age, n_soc = load_all(db, only_state_fips=DC_STATE_FIPS)
            print(f"Loaded {VINTAGE_LABEL} ACS for DC's wards: {n_eth} ethnicity, {n_age} age, {n_soc} socioeconomic rows.")
            return
        if args.education_only:
            print(f"Loaded {VINTAGE_LABEL} educational attainment for {load_education_only(db)} counties.")
            return
        n_ethnicity, n_age, n_socioeconomic = load_all(db)
        print(f"Loaded {VINTAGE_LABEL} ACS 5-Year Estimates for {n_ethnicity} counties (ethnicity), "
              f"{n_age} counties (age), {n_socioeconomic} counties (socioeconomic).")
    finally:
        db.close()


if __name__ == "__main__":
    main()
