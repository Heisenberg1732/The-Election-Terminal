"""SQLAlchemy models per the data model in CLAUDE.md.

Nothing in this module seeds actual races, candidates, or results — those are
populated exclusively by the ingestion scripts in ingestion/, sourced from
Ballotpedia/SoS data, never hardcoded here.
"""
import enum
from datetime import date, datetime, time

from sqlalchemy import Boolean, Date, DateTime, Enum, Float, ForeignKey, Index, Integer, String, Time
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class OfficeType(str, enum.Enum):
    SENATE = "SENATE"
    HOUSE = "HOUSE"
    # A special House election for a seat vacated mid-term (resignation,
    # death, expulsion) — kept as its own OfficeType, not a flag on HOUSE,
    # so it gets its own map/nav section entirely separate from each
    # district's regular-cycle race (see CLAUDE.md's no-fabrication rule:
    # a special election is a genuinely different contest, often with a
    # different candidate field and date, not a variant of the regular one).
    HOUSE_SPECIAL = "HOUSE_SPECIAL"
    # A special U.S. Senate election for a seat vacated mid-term (2027: Minnesota, after Amy Klobuchar resigns to become governor) -- its own OfficeType for the same reason as
    # HOUSE_SPECIAL: a different contest, date and field from the seat's regular-cycle race, with its own "Senate (Special)" map and menu entry.
    SENATE_SPECIAL = "SENATE_SPECIAL"
    GOVERNOR = "GOVERNOR"
    LIEUTENANT_GOVERNOR = "LIEUTENANT_GOVERNOR"
    ATTORNEY_GENERAL = "ATTORNEY_GENERAL"
    SECRETARY_OF_STATE = "SECRETARY_OF_STATE"
    BALLOT_MEASURE = "BALLOT_MEASURE"
    OTHER_STATEWIDE = "OTHER_STATEWIDE"
    # A modeled/hypothetical scenario (see app/services/margin_scenario_service.py),
    # never a real 2026 race — kept as its own OfficeType precisely so it can
    # be filtered out of every endpoint that lists real races (state_races)
    # rather than relying on client-side omission.
    HYPOTHETICAL_MARGIN = "HYPOTHETICAL_MARGIN"
    # A real STATE legislative chamber seat (currently Alaska's own 40 real
    # State House districts only -- see ingestion/load_ak_state_house_races.py
    # and app/services/alaska_client.py's own module docstring). Kept
    # distinct from HOUSE (which means the FEDERAL US House everywhere else
    # in this app) since it's a genuinely different real office with its
    # own real candidates/party control, not a variant of it. Office.district
    # holds the real Alaska House district number ("1".."40"), same string-
    # keyed convention District uses -- but geometry comes from
    # AlaskaHouseDistrict, never the federal District model.
    STATE_HOUSE = "STATE_HOUSE"
    # State legislative seats everywhere else (Alaska's lower chamber stays STATE_HOUSE, above). One Office
    # per chamber + official district id (Office.district keeps the native Census SLD code, e.g. "001",
    # "37B"); the nonpartisan Nebraska Legislature is STATE_LEG_UPPER. Kept apart from the federal HOUSE and
    # from the live-results/ticker machinery (see STATE_LEGISLATIVE_OFFICE_TYPES below).
    STATE_LEG_UPPER = "STATE_LEG_UPPER"
    STATE_LEG_LOWER = "STATE_LEG_LOWER"


# Excluded from the live-results sweeps and the election-night ticker: no live provider covers these
# seats, and thousands of them must not flood those feeds.
STATE_LEGISLATIVE_OFFICE_TYPES = (OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER)


class HistoricalOfficeType(str, enum.Enum):
    """Raw historical-election input data (President/Senate/Governor, 2000-
    present), used only to compute HYPOTHETICAL_MARGIN scenarios — a
    separate taxonomy from OfficeType since this isn't a 2026 race the app
    renders, just source data for the lean/swing calculation."""

    PRESIDENT = "PRESIDENT"
    SENATE = "SENATE"
    GOVERNOR = "GOVERNOR"


class ElectionType(str, enum.Enum):
    PRIMARY = "PRIMARY"
    GENERAL = "GENERAL"


class RaceStatus(str, enum.Enum):
    UPCOMING = "UPCOMING"
    LIVE = "LIVE"
    CALLED = "CALLED"


class CallBasis(str, enum.Enum):
    """How a CALLED race actually got called -- see
    app/services/race_calling_service.py. Never conflated in the UI: a
    provider-certified result and this app's own arithmetic projection are
    disclosed with different language (see CandidateResult.is_final's
    frontend usage vs. Race.call_basis), the same way a modeled Margin Map
    scenario is never shown with the same styling as a real reported result.
    """

    # The results provider itself marked every candidate's snapshot
    # is_final=True -- a real certified/official call from the source
    # (AP, a state's own ENR system marking "certified":true, etc.).
    PROVIDER_FINAL = "PROVIDER_FINAL"
    # No provider certification exists (many of this app's scrapers never
    # emit is_final=True at all -- see florida_client.py's module
    # docstring), but the leader's real vote total already exceeds what the
    # trailing candidate could reach even winning 100% of this app's own
    # real, disclosed precinct_ratio_votes_left estimate. Pure arithmetic on real
    # reported numbers, never a statistical/demographic prediction -- see
    # race_calling_service.is_mathematically_clinched for the exact rule
    # and its minimum-reporting safety margin.
    MATH_CLINCHED = "MATH_CLINCHED"
    # A race the news networks' decision desks (NBC News's results feed: its own projected-winner flag) have called. Adopted by owner decision 2026-11-03 so this app's
    # calls follow the same projections the major networks make; still requires the projected winner to be the current statewide vote leader (see live_updater).
    NETWORK_PROJECTION = "NETWORK_PROJECTION"
    # This site's own model (app/services/us_call_model.py via model_call_service), from the count it holds; no network's call is read.
    MODEL_PROJECTION = "MODEL_PROJECTION"


class PrimaryType(str, enum.Enum):
    """How a state administers its primaries — see StatePrimaryType. Only
    meaningful for turnout projection (app/services/turnout_service.py):
    gates whether a projected primary turnout gets capped by registered-
    party-member counts, since that cap only makes sense where voting in a
    party's primary actually requires being registered with that party."""

    OPEN = "OPEN"  # any registered voter may vote in either party's primary
    CLOSED = "CLOSED"  # only voters registered with that party may vote in its primary
    SEMI_CLOSED = "SEMI_CLOSED"  # unaffiliated voters may pick a party's primary; registered-party voters must vote their own
    BLANKET = "BLANKET"  # all candidates on one nonpartisan ballot (CA/WA top-two, AK top-four, LA jungle primary)


class State(Base):
    __tablename__ = "states"

    fips: Mapped[str] = mapped_column(String(2), primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    abbr: Mapped[str] = mapped_column(String(2), nullable=False, unique=True)
    # A state normally has one IANA tz id; split-timezone states list more than one.
    timezone_ids: Mapped[str] = mapped_column(String, nullable=False)  # comma-separated IANA tz ids

    counties: Mapped[list["County"]] = relationship(back_populates="state")
    offices: Mapped[list["Office"]] = relationship(back_populates="state")
    poll_closes: Mapped[list["PollClose"]] = relationship(back_populates="state")
    districts: Mapped[list["District"]] = relationship(back_populates="state")


class County(Base):
    """The map's drill-down geographic unit within a state.

    Usually a real county (5-digit Census FIPS). Maine is a deliberate
    exception: Maine reports election results by township/minor civil
    division rather than county, so for ME this table holds Census county
    subdivision (COUSUB) records instead — 10-digit GEOIDs, hence the wider
    fips column. The rest of the app treats these identically either way.
    """

    __tablename__ = "counties"

    fips: Mapped[str] = mapped_column(String(12), primary_key=True)  # 5-digit county FIPS, or 10-digit COUSUB GEOID (Maine)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    geometry_geojson: Mapped[str | None] = mapped_column(String, nullable=True)  # cached simplified geometry
    # Real IANA timezone id for this county specifically (e.g.
    # "America/Kentucky/Louisville"), computed geometrically from a real,
    # OpenStreetMap-derived timezone-boundary dataset (see app/geo/
    # compute_county_timezones.py) -- not looked up from state_timezones.py,
    # which only lists which zone(s) a *state* touches, not which county is
    # in which. Only populated for counties in a state with more than one
    # timezone (see STATE_TIMEZONES) -- null elsewhere, since a single-zone
    # state's county timezone is already fully implied by its state and
    # storing it there would be redundant, unsourced-feeling duplication.
    timezone: Mapped[str | None] = mapped_column(String, nullable=True)

    state: Mapped["State"] = relationship(back_populates="counties")


class AlaskaHouseDistrict(Base):
    """Alaska's real 40 State House Districts -- the live-results
    drill-down geographic unit for Alaska's real 2026 Senate/House/
    Governor races specifically (see app/services/alaska_client.py's
    module docstring), NOT a replacement for County's Alaska rows, which
    stay real boroughs/census areas and continue backing Margin Maps'
    historical shading there (see ingestion/
    historical_county_results_ak_senate_governor.csv) — two genuinely
    different, both-real geographies for the same state, not a conflict.
    ResultSnapshot.county_fips holds this table's district_number for a
    live AK race's county-level rows, and a real County.fips for
    everything else (including AK's own HYPOTHETICAL_MARGIN scenario
    race) — see that column's own docstring.

    Kept as its own table rather than repurposing County (the way Maine's
    townships do) specifically to avoid breaking that real, separately-
    sourced Alaska historical data — and rather than reusing District (US
    House congressional districts) because seed_house_races.py,
    load_cook_pvi.py, and the district-scoped map routes all assume every
    District row corresponds 1:1 to a congressional seat, which these
    aren't.

    Boundaries: Census's real cb_*_02_sldl_500k cartographic file (see
    app/geo/load_boundaries.py's load_ak_house_districts/
    seed_ak_house_districts) — LSY=2022 confirms this reflects Alaska's
    real court-ordered post-redistricting-litigation map, current for the
    2026 cycle.
    """

    __tablename__ = "alaska_house_districts"

    # Zero-padded "01".."40" -- the same real district-number prefix
    # Alaska's own precinct-CSV Pct_Id scheme already uses (e.g.
    # "01-600" is District 1's precinct 600), so alaska_client.py needs no
    # reformatting to key results by this same string.
    district_number: Mapped[str] = mapped_column(String(2), primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)  # e.g. "State House District 1"
    geometry_geojson: Mapped[str | None] = mapped_column(String, nullable=True)


class AlaskaHouseDistrictVoterRegistration(Base):
    """Real registered-voter counts per Alaska State House District --
    AlaskaHouseDistrict's counterpart to CountyVoterRegistration, backing
    the Voter Registration Map for Alaska specifically (see that model's
    docstring for why Alaska needs its own separate table rather than
    reusing County/CountyVoterRegistration: boroughs stay real, separate,
    already-sourced geography that must keep working unmodified).

    Real, sourced, and -- unlike the existing borough-level
    CountyVoterRegistration rows for Alaska, which needed their own GIS
    spatial join against a precinct layer because no DOE-published
    precinct-to-borough table exists -- these come directly from the
    Alaska Division of Elections' own real, already-computed "VOTER COUNT
    IN HOUSE DISTRICT" subtotal rows in its own "Voters Count by Party and
    Precinct" report, requiring no crosswalk/aggregation of this app's own
    at all (see ingestion/load_ak_house_district_voter_registration.py).
    """

    __tablename__ = "alaska_house_district_voter_registration"

    district_number: Mapped[str] = mapped_column(
        ForeignKey("alaska_house_districts.district_number"), primary_key=True
    )
    registered_voters: Mapped[int] = mapped_column(Integer, nullable=False)
    dem_registered_voters: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rep_registered_voters: Mapped[int | None] = mapped_column(Integer, nullable=True)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(String, nullable=True)

    @property
    def county_fips(self) -> str:
        """Same "HistoricalCountyResult-like" duck-typed shape as
        AlaskaHouseDistrictHistoricalResult's own county_fips property --
        lets a row here satisfy margin_scenario_service.compute_independent_
        pool's real "CountyVoterRegistration-like" contract unchanged."""
        return self.district_number


class Place(Base):
    """Every real incorporated Census "place" (city/town) nationally (see
    app/geo/load_places.py) -- the full roster, not just each state's top
    10. The map only ever shows a small selection at once (a state's top
    10 + capital, or a single House district's own top 5 + capital -- see
    select_top_places), computed live from this table per request rather
    than pre-filtered at ingestion time, since a district's own biggest
    cities aren't necessarily anywhere in the state's overall top 10.
    Name/coordinates/population come straight from the Census Gazetteer +
    Population Estimates Program, never hardcoded (per CLAUDE.md) -- only
    the state->capital-name mapping used to find `is_capital` is a static
    reference table, same class of permanent geographic fact as
    app/geo/state_timezones.py.
    """

    __tablename__ = "places"

    fips: Mapped[str] = mapped_column(String(7), primary_key=True)  # Census place GEOID (2-digit state FIPS + 5-digit place code)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lon: Mapped[float] = mapped_column(Float, nullable=False)
    population: Mapped[int] = mapped_column(Integer, nullable=False)
    is_capital: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    state: Mapped["State"] = relationship()


class CountyVoterRegistration(Base):
    """Total registered voters in a county, regardless of party — real,
    sourced from that state's own Secretary of State / elections division
    voter registration statistics (never derived, estimated, or
    interpolated). Backs the Voter Registration Map. A county absent from
    this table is a disclosed real gap (its source didn't publish a
    county-level breakdown, or hasn't been researched yet), rendered as
    "no data" rather than an invented number.

    dem_registered_voters/rep_registered_voters back the Republican/
    Democratic Voter Registration Map modes — nullable independently of
    registered_voters, since most sourced totals so far were pulled as a
    party-agnostic figure only. A county with a real total but no party
    breakdown (the common case outside NY/NV/NH/ID) simply has these two
    columns null; that's a disclosed gap for those two modes specifically,
    not an invented split of the known total.
    """

    __tablename__ = "county_voter_registration"

    county_fips: Mapped[str] = mapped_column(ForeignKey("counties.fips"), primary_key=True)
    registered_voters: Mapped[int] = mapped_column(Integer, nullable=False)
    dem_registered_voters: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rep_registered_voters: Mapped[int | None] = mapped_column(Integer, nullable=True)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(String, nullable=True)

    county: Mapped["County"] = relationship()


class CountyEthnicity(Base):
    """Real county-level race/ethnicity population counts from the US
    Census Bureau's American Community Survey 5-Year Estimates — backs the
    Demographic Maps' "Ethnic Maps" category (see
    ingestion/load_census_demographics.py, which sources this from ACS
    detail table B03002, "Hispanic or Latino Origin by Race", via the
    no-API-key-required table-based Summary File flat data at
    www2.census.gov, not the api.census.gov endpoint, which now requires a
    signed-up key for actual data queries).

    Each *_alone column is a NON-Hispanic count for that race alone (ACS's
    own convention — Hispanic/Latino is asked as a separate ethnicity
    question, not a race, so it's its own mutually-exclusive column here
    rather than double-counted inside e.g. white_alone). These seven
    columns are mutually exclusive and sum to total_population:
    white_alone + black_alone + hispanic_latino + asian_alone +
    american_indian_alaska_native_alone +
    native_hawaiian_pacific_islander_alone + two_or_more_or_other.

    two_or_more_or_other combines ACS's own "Two or more races" and "Some
    other race alone" (both non-Hispanic) into one bucket -- both are
    small, residual categories nationally, and this app's UI shows them as
    a single "Two or More Races / Other" subcategory rather than adding an
    eighth near-empty button for most counties.

    Nullable columns reflect a real ACS data-quality suppression
    (published as -666666666 in the source file) for a very small
    population/county, never an invented zero -- see
    load_census_demographics.py's _int_or_none.

    The *_vap columns are the same seven groups' real VOTING-AGE (18 and
    older) population instead of total population -- sourced from ACS's
    race-iteration "Sex by Age" tables (B01001B/C/D/E/F/G/H/I, plus the
    base B01001 for total_voting_age_population across every race) rather
    than derived by scaling total_population, since age distribution
    varies meaningfully by race/ethnicity group and a scaled estimate
    would silently misstate it. This is age-based only -- it does NOT
    filter by citizenship, so it's a real "old enough to vote" population,
    not a "legally eligible to vote" one (Citizen Voting Age Population,
    a separate, less timely Census Bureau special tabulation this app
    doesn't source). Demographic Maps' Ethnic Maps category shows these
    columns, not the total-population ones above, since "where do voters
    of each group live" is the real question that map answers.
    """

    __tablename__ = "county_ethnicity"

    county_fips: Mapped[str] = mapped_column(ForeignKey("counties.fips"), primary_key=True)
    total_population: Mapped[int] = mapped_column(Integer, nullable=False)
    white_alone: Mapped[int | None] = mapped_column(Integer, nullable=True)
    black_alone: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hispanic_latino: Mapped[int | None] = mapped_column(Integer, nullable=True)
    asian_alone: Mapped[int | None] = mapped_column(Integer, nullable=True)
    american_indian_alaska_native_alone: Mapped[int | None] = mapped_column(Integer, nullable=True)
    native_hawaiian_pacific_islander_alone: Mapped[int | None] = mapped_column(Integer, nullable=True)
    two_or_more_or_other: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_voting_age_population: Mapped[int | None] = mapped_column(Integer, nullable=True)
    white_alone_vap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    black_alone_vap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hispanic_latino_vap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    asian_alone_vap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    american_indian_alaska_native_alone_vap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    native_hawaiian_pacific_islander_alone_vap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    two_or_more_or_other_vap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # ACS 5-Year Estimates vintage, e.g. "2019-2023" -- the survey years
    # this vintage's estimates were collected across, per Census's own
    # naming convention for a 5-year period estimate.
    vintage: Mapped[str] = mapped_column(String, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)

    county: Mapped["County"] = relationship()


class CountyAgeDistribution(Base):
    """Real county-level age breakdown from the US Census Bureau's ACS
    5-Year Estimates — backs Demographic Maps' "Age Maps" category (see
    ingestion/load_census_demographics.py, sourced from ACS detail table
    B01001 "Sex by Age" -- the same table CountyEthnicity.
    total_voting_age_population is itself computed from, so this reuses
    that same already-fetched data rather than a second real download).

    Four real Census age bins, each a share of total_population --
    age_18_29 + age_30_44 + age_45_64 + age_65_plus, chosen for their real
    electoral relevance (age_18_29 is the classic "young voter" cohort;
    age_65_plus is the classic "senior voter" cohort) rather than the
    Census's own finer default age brackets, which don't map as directly
    onto anything this app's users would ask "where do voters of this age
    live" about. The non-voting-age population (under 18) is deliberately
    not one of Age Maps' own subcategories -- this table doesn't need a
    fifth column for it just to sum cleanly, since nothing here is
    presented as summing to 100%.

    Nullable columns reflect a real ACS data-quality suppression
    (-666666666 in the source file) for a very small county, never an
    invented number -- same convention as every other Demographic Maps
    table.
    """

    __tablename__ = "county_age_distribution"

    county_fips: Mapped[str] = mapped_column(ForeignKey("counties.fips"), primary_key=True)
    total_population: Mapped[int] = mapped_column(Integer, nullable=False)
    age_18_29: Mapped[int | None] = mapped_column(Integer, nullable=True)
    age_30_44: Mapped[int | None] = mapped_column(Integer, nullable=True)
    age_45_64: Mapped[int | None] = mapped_column(Integer, nullable=True)
    age_65_plus: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vintage: Mapped[str] = mapped_column(String, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)

    county: Mapped["County"] = relationship()


class CountyEducation(Base):
    """Real county-level educational attainment from the US Census Bureau's
    American Community Survey 5-Year Estimates, table B15003 ("Educational
    Attainment for the Population 25 Years and Over") -- backs the Demographic
    Maps' "Education Maps" category (see ingestion/load_census_demographics.py).

    Every column is a real count of people 25 and older whose HIGHEST level
    attained is that one (the levels are mutually exclusive and add up to
    population_25_plus), from these B15003 lines: no_schooling = 2;
    grade_school = 3-12 (nursery through 8th grade); some_high_school = 13-16
    (9th to 12th grade, no diploma); high_school_diploma = 17 + 18 (diploma or
    GED); some_college = 19 + 20 (less than or more than a year, no degree);
    associate = 21; bachelors = 22; masters = 23; professional = 24 (professional
    school degree, e.g. law or medicine); doctorate = 25. Shares are computed at
    read time against population_25_plus, never stored.

    A column is NULL where the Census suppressed any of its lines (-666666666) for
    a very small county -- never an invented number.
    """

    __tablename__ = "county_education"

    county_fips: Mapped[str] = mapped_column(ForeignKey("counties.fips"), primary_key=True)
    population_25_plus: Mapped[int | None] = mapped_column(Integer, nullable=True)
    no_schooling: Mapped[int | None] = mapped_column(Integer, nullable=True)
    grade_school: Mapped[int | None] = mapped_column(Integer, nullable=True)
    some_high_school: Mapped[int | None] = mapped_column(Integer, nullable=True)
    high_school_diploma: Mapped[int | None] = mapped_column(Integer, nullable=True)
    some_college: Mapped[int | None] = mapped_column(Integer, nullable=True)
    associate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bachelors: Mapped[int | None] = mapped_column(Integer, nullable=True)
    masters: Mapped[int | None] = mapped_column(Integer, nullable=True)
    professional: Mapped[int | None] = mapped_column(Integer, nullable=True)
    doctorate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vintage: Mapped[str] = mapped_column(String, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)


class CountySocioeconomic(Base):
    """Real county-level socioeconomic indicators from the US Census
    Bureau's American Community Survey 5-Year Estimates — backs the
    Demographic Maps' "Socioeconomic Maps" category (see
    ingestion/load_census_demographics.py). Sourced from ACS detail tables
    B19013 (median household income), B17001 (poverty status), B15003
    (educational attainment), and B23025 (employment status) -- the same
    no-API-key table-based Summary File source as CountyEthnicity.

    Rates (poverty rate, % bachelor's-or-higher, unemployment rate) are
    deliberately NOT stored here, only their real numerator/denominator
    counts -- computed fresh at read time in
    app/api/routes_map.py (same "transparent function of the underlying
    real counts, never a separately-editable derived number" principle as
    app/services/polling_service.py's averaging).

    poverty_universe is smaller than total_population (it excludes
    institutionalized populations, people in college dorms/military
    barracks, etc. -- whoever ACS's poverty universe excludes), and
    population_25_plus is smaller still -- each rate's own real denominator
    is stored alongside its numerator rather than reused from
    CountyEthnicity.total_population, which would silently misstate the
    rate for any county where these universes diverge.

    Nullable columns reflect a real ACS data-quality suppression
    (-666666666 in the source file) for a very small county, never an
    invented number.
    """

    __tablename__ = "county_socioeconomic"

    county_fips: Mapped[str] = mapped_column(ForeignKey("counties.fips"), primary_key=True)
    median_household_income: Mapped[int | None] = mapped_column(Integer, nullable=True)
    poverty_universe: Mapped[int | None] = mapped_column(Integer, nullable=True)
    below_poverty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    population_25_plus: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bachelors_or_higher: Mapped[int | None] = mapped_column(Integer, nullable=True)
    civilian_labor_force: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unemployed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vintage: Mapped[str] = mapped_column(String, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)

    county: Mapped["County"] = relationship()


class VoterRegistrationSource(Base):
    """Tracks one state's real voter-registration data source for
    app/services/voter_registration_updater.py's recurring refresh job --
    not the registration numbers themselves (see CountyVoterRegistration
    for those), just where they come from and how often that source
    actually publishes a new one.

    check_interval_days is a real, observed re-check cadence for THIS
    state's own source (e.g. New Hampshire's Secretary of State publishes
    its "Party Registration History" report on a real, observed roughly-
    quarterly schedule -- confirmed live against that report's own past
    dates: Feb/May/Aug/Nov each year -- so checking every 7 days is more
    than frequent enough to pick up a new report within about a week of
    real publication without hammering their server daily for a dataset
    that only changes four times a year). This is deliberately NOT a
    single global interval for every state -- a state whose board of
    elections publishes monthly, weekly, or continuously would get its own
    real, separately-researched value here rather than inheriting one
    state's cadence. A state with no row here simply isn't in the
    automated refresh loop yet (see voter_registration_updater.FETCHERS),
    not silently checked on some made-up default.

    last_checked_at records every real check attempt (whether or not it
    found a newer report); last_known_as_of records the as_of_date of the
    real report actually loaded most recently -- kept separate so "we
    checked recently" and "the data is recent" are never conflated (sos.nh.gov
    could be checked today and still have last posted back in August).
    """

    __tablename__ = "voter_registration_sources"

    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), primary_key=True)
    check_interval_days: Mapped[int] = mapped_column(Integer, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_known_as_of: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str] = mapped_column(String, nullable=False)

    state: Mapped["State"] = relationship()


class PollingRefreshState(Base):
    """Tracks the single global daily polling-refresh job's own last-run
    time (see app/services/polling_updater.py) -- one row (id=1, a fixed
    singleton key), not per-state or per-race, since the underlying real
    source it checks (Wikipedia's own polling tables, which themselves
    aggregate real polls from dozens of individual pollsters per race) is
    swept across every real eligible race in one run each time, not one
    state's own source on its own separate schedule (contrast with
    VoterRegistrationSource, which genuinely is per-state).

    last_run_log_path points at that run's own full real output (see
    scripts/logs/polling_refresh_*.log) rather than storing the (often
    large) output text in the database itself.
    """

    __tablename__ = "polling_refresh_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_log_path: Mapped[str | None] = mapped_column(String, nullable=True)


class HistoricalCountyResult(Base):
    """One county's real, sourced two-party vote totals for one past
    President/Senate/Governor election (2000-present) — raw input data for
    app/services/margin_scenario_service.py's lean/uniform-swing
    calculation, never displayed directly.

    Never generated or estimated (see CLAUDE.md's no-fabrication rule) —
    sourced per ingestion/load_historical_county_results.py's CSVs, each row
    citing source_url. county_fips (the FK, used everywhere downstream) is
    nullable: a county whose FIPS/name in the historical source doesn't
    cleanly match the live County table (e.g. Connecticut's pre-2022
    counties vs. today's planning regions) is loaded with county_fips=None
    and reported as an unmatched row by the loader, rather than silently
    mis-joined or dropped. source_county_fips is always populated with
    whatever identifier the CSV row itself carried — kept separately so two
    different *unmatched* counties in the same state/year/office don't
    collide on a shared county_fips=None when the loader checks for an
    existing row to update.

    Natural key for upsert (enforced in Python by the loader, not a DB
    constraint, matching this app's other loaders): (source_county_fips,
    office_type, year, race_label). race_label distinguishes the rare
    same-year double Senate race (e.g. Georgia 2020's regular + special
    elections) — "" for every normal single race.
    """

    __tablename__ = "historical_county_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False, index=True)
    county_fips: Mapped[str | None] = mapped_column(ForeignKey("counties.fips"), nullable=True)
    source_county_fips: Mapped[str] = mapped_column(String, nullable=False)
    office_type: Mapped[HistoricalOfficeType] = mapped_column(Enum(HistoricalOfficeType), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    race_label: Mapped[str] = mapped_column(String, nullable=False, default="")
    rep_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dem_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    other_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_url: Mapped[str] = mapped_column(String, nullable=False)


class AlaskaHouseDistrictHistoricalResult(Base):
    """AlaskaHouseDistrict's counterpart to HistoricalCountyResult -- the
    same real, sourced two-party vote totals for a past President/Senate/
    Governor election, but keyed to Alaska's own 40 real State House
    Districts instead of its boroughs/census areas, backing Margin Maps
    specifically for Alaska (see that model's own docstring for why every
    OTHER real Alaska election view in this app already uses these same
    districts as its county substitute; Margin Maps were the one holdout,
    because no real district-level historical source had been found yet
    when they were first built).

    Deliberately only 2000-Alaska's-current-districts-first-used-in cycles
    are ever loaded here -- concretely 2022 (Senate + Governor) and 2024
    (President), the ONLY two real cycles margin_scenario_service.py's own
    model actually consumes (see that module's docstring, point 1) AND the
    only two real cycles cast under Alaska's CURRENT district lines (the
    2021 Alaska Redistricting Board plan, first used in the 2022 election).
    An earlier cycle's results were cast under different, incompatible
    district boundaries and would misattribute real historical votes to
    the wrong district if loaded here under today's numbering -- see
    ingestion/ak_raw/build_district_historical.py's own module docstring.

    county_fips is a real property, not a mapped column: it returns
    district_number under that name so a row here satisfies the exact same
    "HistoricalCountyResult-like object" duck-typed shape margin_scenario_
    service.py's own pure functions already accept (compute_actual_share,
    compute_turnout_baseline, compute_state_scenario, ...) -- no changes
    needed to that module's own computation logic to consume these rows
    alongside (for Alaska specifically, in place of) real County-keyed
    ones. state_fips is likewise a fixed real property (Alaska's own,
    "02") rather than a stored column, since every row here is Alaska's.
    """

    __tablename__ = "ak_house_district_historical_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    district_number: Mapped[str] = mapped_column(
        ForeignKey("alaska_house_districts.district_number"), nullable=False
    )
    office_type: Mapped[HistoricalOfficeType] = mapped_column(Enum(HistoricalOfficeType), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    race_label: Mapped[str] = mapped_column(String, nullable=False, default="")
    rep_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dem_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    other_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_url: Mapped[str] = mapped_column(String, nullable=False)

    @property
    def county_fips(self) -> str:
        return self.district_number

    @property
    def state_fips(self) -> str:
        return "02"


class MarginScenarioCountyDetail(Base):
    """One county's real breakdown of the two levers behind a Margin Map
    hypothetical scenario's swing (see app/services/margin_scenario_service.py):
    how many additional turnout votes, and how many converted registered
    independents, this county's own share of the statewide swing represents.

    Keyed by office_id, not race_id — Office is the stable per-state/
    per-scenario identity (see ingestion/compute_margin_scenarios.py, which
    creates exactly one Race per Office here), so this joins through the
    same Office a scenario's Race already hangs off of.

    independents_needed/independents_available are nullable together: a
    county with no sourced registered_voters total at all (see
    CountyVoterRegistration's own docstring) has no real independent
    count to draw from, so the whole gap for that county is closed via
    turnout_votes_needed alone, never a guessed independent figure. A
    county WITH data that simply doesn't need any conversion in this
    scenario gets 0, not null — null means "unknown," 0 means "known and
    zero."

    independents_needed's SIGN is the direction, not just the magnitude
    (see margin_scenario_service.compute_state_scenario's own docstring on
    is_worst_case_defection): POSITIVE means independents converting
    TOWARD this scenario's target party (the ordinary case, a trailing
    party closing its gap); NEGATIVE means independents defecting AWAY
    from it (the "worst case victory" case, trimming a real blowout down
    to a bare margin). turnout_votes_needed is always non-negative — the
    worst-case-defection branch never adds new turnout, only reallocates
    existing real/estimated turnout between the two parties.
    """

    __tablename__ = "margin_scenario_county_detail"

    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), primary_key=True)
    county_fips: Mapped[str] = mapped_column(ForeignKey("counties.fips"), primary_key=True)
    turnout_votes_needed: Mapped[int] = mapped_column(Integer, nullable=False)
    independents_needed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    independents_available: Mapped[int | None] = mapped_column(Integer, nullable=True)


class District(Base):
    """A US House congressional district — the map's drill-down geographic
    unit for OfficeType.HOUSE, parallel to County for Senate/Governor.
    Boundaries are the 119th Congress's Census cartographic district lines
    (see app/geo/load_boundaries.py), not election data, so this is loaded
    independently of any race/candidate data — a state can show its
    districts before any House race data exists for it at all.
    """

    __tablename__ = "districts"

    fips: Mapped[str] = mapped_column(String(4), primary_key=True)  # Census GEOID: state FIPS + 2-digit district number
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False, index=True)
    district_number: Mapped[str] = mapped_column(String, nullable=False)  # Census CD119FP, e.g. "01"; "00" for at-large
    name: Mapped[str] = mapped_column(String, nullable=False)
    # A state with only one House seat (the whole state is one district) —
    # the map skips the district-list step and goes straight to that
    # district's county/township view, same as it does for Senate/Governor.
    is_at_large: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    geometry_geojson: Mapped[str | None] = mapped_column(String, nullable=True)
    # Cook Political Report's Partisan Voting Index, e.g. "R+9", "D+13",
    # "EVEN" — how many points more Republican/Democratic a district voted
    # than the nation as a whole (2020+2024 presidential results blend).
    # Sourced per district (see ingestion/load_cook_pvi.py); nullable and
    # left null rather than guessed for a district whose current map is too
    # newly redrawn for a reliable recalculated PVI to be available yet.
    cook_pvi: Mapped[str | None] = mapped_column(String, nullable=True)

    state: Mapped["State"] = relationship(back_populates="districts")


class District2024(Base):
    """Pre-2025-2026-redistricting congressional district boundaries — the
    lines actually used in the November 2024 election — for the ~10 states
    whose `District` row now reflects a newer, mid-decade enacted map
    instead (see app/geo/load_boundaries.py's MID_DECADE_REDISTRICTED_STATES).

    Only ever populated for those states: every other state's `District`
    row already *is* its 2024 boundary (Census's cd119 file was never
    updated to reflect a redraw that didn't happen there), so duplicating
    it here would be redundant. Exists solely for the House (Special) map,
    which deliberately shows districts as they existed for the 2024
    election rather than whatever's newly in effect for the regular 2026
    House map — a genuinely different geometry, not a display variant, so
    it gets its own table rather than a flag on District.
    """

    __tablename__ = "districts_2024"

    fips: Mapped[str] = mapped_column(String(4), primary_key=True)  # same Census GEOID scheme as District
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False)
    district_number: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    is_at_large: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    geometry_geojson: Mapped[str | None] = mapped_column(String, nullable=True)
    cook_pvi: Mapped[str | None] = mapped_column(String, nullable=True)


class Office(Base):
    __tablename__ = "offices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[OfficeType] = mapped_column(Enum(OfficeType), nullable=False)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False, index=True)
    district: Mapped[str | None] = mapped_column(String, nullable=True)  # e.g. House district number, or a ballot measure's number/letter ("1", "A")
    # Editorial curation, not a sourced fact — flags this seat as one of the
    # cycle's marquee contests (competitive/high-national-attention), set via
    # ingestion/key_races.csv rather than any live data feed.
    is_key_race: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Only ever populated for OfficeType.BALLOT_MEASURE — a candidate race's
    # office IS its title (e.g. "U.S. Senate"), but a ballot measure needs
    # its own real, sourced title/summary text (see
    # ingestion/load_ballot_measures.py), which no other office type needs.
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    # True only when `description` is the verbatim official ballot
    # question/title text (Secretary of State / AG-certified / enrolled bill
    # language) rather than an AI-paraphrased summary. The frontend quotes
    # `description` only when this is true — a paraphrase must never be
    # displayed as if it were the real ballot language.
    official_text: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Only ever populated for OfficeType.SENATE (see ingestion/senate_classes.csv):
    # the seat's real Senate class ("II"/"III"), whether the 2026 contest is a
    # special election for a vacated seat, and a short sourced note on how the
    # seat came to be on this year's ballot (retirement, vacancy, appointment).
    senate_class: Mapped[str | None] = mapped_column(String, nullable=True)
    # The party that held this seat going into the election (DEM | REP | OTHER): the basis for calling a result a FLIP. From the results feeds' own "previous party"
    # (ingestion/load_previous_party.py); None when unknown -- a flip is never claimed without it.
    previous_party: Mapped[str | None] = mapped_column(String, nullable=True)
    is_special_election: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    election_background: Mapped[str | None] = mapped_column(String, nullable=True)
    election_background_url: Mapped[str | None] = mapped_column(String, nullable=True)
    # Members elected from this district: set only for a multi-member state legislative district (Maryland's
    # House of Delegates has 3 per district, ...). NULL means one seat. Drives "advances" (primary) and
    # "winners" (general) for every one of the top-N, see ingestion/load_state_legislative_races.py.
    seats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seat_position: Mapped[str | None] = mapped_column(String(24), nullable=True)
    term_label: Mapped[str | None] = mapped_column(String(80), nullable=True)

    state: Mapped["State"] = relationship(back_populates="offices")
    races: Mapped[list["Race"]] = relationship(back_populates="office")


class Race(Base):
    __tablename__ = "races"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), nullable=False, index=True)
    election_type: Mapped[ElectionType] = mapped_column(Enum(ElectionType), nullable=False)
    party: Mapped[str | None] = mapped_column(String, nullable=True)  # set for closed primaries
    election_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[RaceStatus] = mapped_column(Enum(RaceStatus), nullable=False, default=RaceStatus.UPCOMING)
    # Only meaningful when status == CALLED -- see CallBasis and
    # race_calling_service. Null for every non-CALLED race.
    call_basis: Mapped[CallBasis | None] = mapped_column(Enum(CallBasis), nullable=True)
    # Set the moment status transitions to CALLED (see live_updater.poll_once).
    # Drives the bounded post-call county-backfill polling window -- without
    # this there'd be no way to tell a race called five minutes ago from one
    # called five months ago, and we'd either poll every CALLED race forever
    # or never pick up late-certified county data (e.g. Wyoming's PbP files,
    # published weeks after election night).
    called_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # A runoff is modeled as its own Race (own date, own candidates who
    # advanced, own results) rather than folded into the first-round
    # primary's row, so the UI can list/select them separately.
    is_runoff: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # True only for a genuine special-election nomination process filling a
    # vacancy created mid-cycle (e.g. South Carolina's real Aug 2026 GOP
    # Senate primary + runoff, called after the regular nominee Lindsey
    # Graham died on 2026-07-11, to pick his replacement on the November
    # ballot) -- a wholly separate real election from that same office's
    # ORIGINAL regular primary (see load_races_candidates.py's
    # _get_or_create_race docstring for why these don't collide as Race
    # rows). Drives the race list's "Senate Special" label (see
    # map_app.js's renderRaceList) so these are never shown as if they were
    # the regular primary. Never true for the eventual GENERAL race itself
    # -- by November there is just one nominee per party, however they got
    # there, so that race is labeled as a normal general election.
    is_special: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # True only for a race actually decided by ranked-choice tabulation
    # rounds (in this app's data: Maine's primaries, when no candidate wins
    # a first-choice majority) — gates whether results are shown as a single
    # statewide tally or as ResultSnapshot.round_number-keyed RCV rounds.
    is_rcv: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Set once live_updater's one-time "final check" poll (see
    # live_updater.FINAL_CHECK_DELAY/_races_due_for_final_check) has run for
    # this race, ~30 days after its own election_date -- a real, live
    # results feed is consulted one more time regardless of the race's
    # current status or how complete its data already looks, to pick up a
    # late-certified vote count (recounts, provisional/military ballots,
    # canvass corrections) this app's earlier, near-real-time polling could
    # never have seen. Null until that check actually runs; never reset
    # afterward -- this is a one-time check, not a recurring poll.
    final_check_completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    office: Mapped["Office"] = relationship(back_populates="races")
    candidates: Mapped[list["Candidate"]] = relationship(back_populates="race")
    results: Mapped[list["ResultSnapshot"]] = relationship(back_populates="race")
    polls: Mapped[list["Poll"]] = relationship(back_populates="race")


class KalshiMapping(Base):
    """Which Kalshi event corresponds to one of this app's races -- just the stable pointer (ingestion/match_kalshi_markets.py finds it
    from Kalshi's public API: a series ticker per office/state, then per-candidate name matching, kept only when real, traded markets
    match this race's actual candidates). The odds are never stored: app/services/kalshi_service.py asks Kalshi live on every request
    and matches each returned market back to a real Candidate row by name at that moment.
    """

    __tablename__ = "kalshi_mappings"

    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), primary_key=True)
    event_ticker: Mapped[str] = mapped_column(String, nullable=False)
    series_ticker: Mapped[str] = mapped_column(String, nullable=False)
    matched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    race: Mapped["Race"] = relationship()


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    party: Mapped[str] = mapped_column(String, nullable=False)
    incumbent: Mapped[bool] = mapped_column(Boolean, default=False)
    # True once a sourced update says this candidate has dropped out. Kept
    # separate from deleting the row so a withdrawal is a visible, reversible
    # state change (re-editable via the same CSV/derivation pipeline) rather
    # than silently erasing the fact they were ever on the ballot.
    withdrawn: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Nullable: only ever set from a real sourced photo (Wikipedia/Wikimedia
    # Commons infobox images, or a reviewed public-use photograph, resolved to a
    # direct file URL) — never generated or guessed. Null and the program's
    # local person-icon URL both represent an unavailable portrait. U.S.
    # Senate, House and governor imports require a reviewed public-use indoor
    # photograph; app.services.us_portrait_policy enforces that on ORM writes.
    photo_url: Mapped[str | None] = mapped_column(String, nullable=True)

    race: Mapped["Race"] = relationship(back_populates="candidates")
    results: Mapped[list["ResultSnapshot"]] = relationship(back_populates="candidate")


class FecCandidateMapping(Base):
    """Which FEC candidate ID corresponds to one of this app's Candidate
    rows -- just the stable pointer (see
    ingestion/match_fec_candidates.py: OpenFEC's /v1/candidates/ endpoint
    filtered by state+office+district+cycle, matched by last name and
    party). The actual fundraising totals (raised/spent/cash on hand) are
    never stored here or anywhere else -- app/services/fec_service.py
    fetches OpenFEC live on every request, so a page refresh always shows
    the candidate's most recently filed totals, never a stale snapshot.

    Keyed by Candidate (not Race, unlike KalshiMapping) since a
    candidate's FEC identity doesn't depend on which of this app's races
    they're attached to -- one real person, one FEC candidate_id.
    """

    __tablename__ = "fec_candidate_mappings"

    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), primary_key=True)
    fec_candidate_id: Mapped[str] = mapped_column(String, nullable=False)
    matched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    candidate: Mapped["Candidate"] = relationship()


class ResultSnapshot(Base):
    __tablename__ = "result_snapshots"
    # Every hot-path query in this app filters by race_id first (almost
    # always further narrowed by county_fips) -- with 2.5M+ real rows
    # accumulated over a live cycle and no index, each one was a full table
    # scan. Composite so a plain race_id filter (leftmost column) and a
    # race_id+county_fips filter (the common "statewide" or "this county"
    # shape) both hit it.
    __table_args__ = (Index("ix_result_snapshots_race_id_county_fips", "race_id", "county_fips"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), nullable=False)
    # Null => statewide/district-level total. Populated => a geographic
    # drill-down row -- normally a real County.fips, but for Alaska's live
    # 2026 Senate/House/Governor races this instead holds a real
    # AlaskaHouseDistrict.district_number (see that model's docstring for
    # why Alaska specifically needs a second, non-County geographic key;
    # AK's own HYPOTHETICAL_MARGIN scenario race is the one AK exception
    # that still uses a real County.fips here, same as every other state).
    # Deliberately NOT a DB-level ForeignKey (was
    # ForeignKey("counties.fips") until this AK rework) so it can hold
    # either table's real id -- every write site already only ever inserts
    # an id it just fetched from the matching real table, so the FK wasn't
    # catching anything app code doesn't already guarantee.
    county_fips: Mapped[str | None] = mapped_column(String(12), nullable=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), nullable=False)
    # Nullable: some sourced results only confirm a winner/margin description
    # ("won easily," "unopposed") without a precise certified count — better to
    # show that gap in the UI than to invent a number.
    votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vote_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    pct_reporting: Mapped[float] = mapped_column(Float, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_final: Mapped[bool] = mapped_column(Boolean, default=False)
    # Nullable: unknown/not-yet-determined unless a source (or our own
    # certain-winner inference for a final result) explicitly says so.
    winner: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # True if this candidate advances to a runoff (only meaningful on a
    # non-final first-round result that triggered one).
    advanced: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # 1-indexed RCV tabulation round (only set for Race.is_rcv races' statewide
    # rows — county-level data is first-choice only, no per-round breakdown is
    # published). A candidate has one row per round they were still active in;
    # their absence in round N+1 after appearing in round N means they were
    # eliminated after round N — that's derived, not separately stored.
    round_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # What pct_reporting measures for this row -- see results_provider.
    # REPORTING_BASES. Nullable (not defaulted to "unknown") so rows written
    # before this column existed stay distinguishable from a provider that
    # actually declared "unknown". Added for the 2026 general (see
    # improvements.txt plan section 2a); app/db.py's _ensure_columns backfills
    # the column onto an existing table.
    reporting_basis: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # The source's own "last updated" stamp, when it publishes one (see
    # RaceResultRecord.source_published_at) -- distinct from `timestamp`,
    # which is when this app fetched it.
    source_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_provider: Mapped[str | None] = mapped_column(String(160), nullable=True)

    race: Mapped["Race"] = relationship(back_populates="results")
    candidate: Mapped["Candidate"] = relationship(back_populates="results")


class MunicipalSnapshot(Base):
    """One candidate's tally in one MUNICIPALITY (a Census county subdivision: a township, city, town, borough or village) -- the "Subdivision by: Municipality" map of NJ, PA, IL, NY, MI and AR.

    Deliberately NOT stored in result_snapshots: those rows feed the live pipeline (county backfill, "counties reporting", race calls) which counts a row's county_fips as a county, and a
    municipality is not one. Rows come from official files loaded by ingestion/load_municipal_results.py (never from a guess); a municipality with no row simply has no results. Same
    field meanings as ResultSnapshot, so the map's shared candidate/margin code reads either."""

    __tablename__ = "municipal_snapshots"
    __table_args__ = (Index("ix_municipal_snapshots_race_geoid", "race_id", "municipality_geoid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), nullable=False)
    # The Census county-subdivision GEOID (state + county + subdivision: 10 digits), the key of app/geo/municipal_boundaries' geometry.
    municipality_geoid: Mapped[str] = mapped_column(String(12), nullable=False)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), nullable=False)
    votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vote_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    pct_reporting: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_final: Mapped[bool] = mapped_column(Boolean, default=False)
    winner: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    advanced: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(160), nullable=True)      # who published it (e.g. "Bergen County Clerk")
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    candidate: Mapped["Candidate"] = relationship()


class PrecinctSnapshot(Base):
    """One candidate's tally in one PRECINCT (a Census 2020 voting district, see app/geo/precinct_boundaries.py) -- the "Subdivision by: Precinct" map of every state without the municipal map.

    Its own table for the same reason as municipal_snapshots: result_snapshots rows feed the live pipeline (county backfill, "counties reporting", race calls), which counts a row's county_fips as a
    county, and a precinct is not one. Rows come from official files loaded by ingestion/load_precinct_results.py or a state builder (never from a guess); a precinct with no row has no results."""

    __tablename__ = "precinct_snapshots"
    __table_args__ = (Index("ix_precinct_snapshots_race_geoid", "race_id", "precinct_geoid"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), nullable=False)
    # Opaque key of the boundary feature: Census VTD GEOID, or county FIPS +
    # native source ID for a verified source-specific edition (Arkansas 2026).
    precinct_geoid: Mapped[str] = mapped_column(String(24), nullable=False)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), nullable=False)
    votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vote_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    pct_reporting: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_final: Mapped[bool] = mapped_column(Boolean, default=False)
    winner: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    advanced: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    candidate: Mapped["Candidate"] = relationship()


# Covers distinct unit/candidate keys and the exact existing authority order.
# Added after columns are declared so the expression compiles for each dialect.
from app.services.snapshot_selection import authority_order
Index("ix_result_snapshots_authority", ResultSnapshot.race_id,
      ResultSnapshot.county_fips, ResultSnapshot.candidate_id,
      *authority_order(ResultSnapshot))
# Only statewide rows participate in provider-roster selection. A small
# partial index avoids sorting all statewide batches to find one source tip.
Index("ix_result_snapshots_statewide_provider", ResultSnapshot.race_id,
      ResultSnapshot.is_final.desc(), ResultSnapshot.timestamp.desc(),
      ResultSnapshot.id.desc(), ResultSnapshot.source_provider,
      sqlite_where=ResultSnapshot.county_fips.is_(None),
      postgresql_where=ResultSnapshot.county_fips.is_(None))


class Poll(Base):
    """A single real, sourced poll for a race — the "aggregate poll" shown in
    the UI is a plain average of a race's Poll rows (see
    app/api/routes_map.py's polling endpoint), computed at read time rather
    than stored, so it's always a transparent function of the underlying
    polls rather than a separately-editable number that could drift from
    them.

    Only ever populated from real, published polls (see
    ingestion/load_polls.py / ingestion/polls.csv) — never generated,
    estimated, or interpolated by this app. A race with no qualifying public
    polling simply has zero Poll rows; the UI shows "no polling available"
    rather than a fabricated number.

    A poll from a pollster with a campaign/party/PAC affiliation is included
    (not excluded), but house_effect_party/house_effect_pts records that
    pollster's known partisan lean — sourced from independent pollster-
    rating research (e.g. Silver Bulletin's mean-reverted bias), not this
    app's own judgment — so the aggregate endpoint can correct for it before
    averaging rather than either ignoring the lean or ignoring the poll.
    """

    __tablename__ = "polls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), nullable=False, index=True)
    pollster: Mapped[str] = mapped_column(String, nullable=False)
    # The last day the poll was in the field -- what "latest data as of this
    # race's election date" means: only polls with field_end_date on or
    # before the race's own election_date are ever loaded for it, so a past
    # race's aggregate reflects what was known at the time, not hindsight.
    field_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    sample_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    population: Mapped[str | None] = mapped_column(String, nullable=True)  # "LV" | "RV" | "A", when reported
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    # Nullable: null means this pollster has no known partisan lean (the
    # common case) and the poll is averaged in as-is. When set, "REP"/"DEM"
    # is the party this pollster's results have historically skewed toward
    # and house_effect_pts (0-1 fraction, same convention as pct) is how
    # much — both from independent pollster-rating research, cited per row
    # in ingestion/polls.csv, not calculated by this app.
    house_effect_party: Mapped[str | None] = mapped_column(String, nullable=True)
    house_effect_pts: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Ranked-choice polls publish two sets of numbers from the same sample: the first-choice shares and the result after the ranked-choice rounds. NULL (the usual case) and
    # "FIRST_CHOICE" are an ordinary topline; "FINAL_ROUND" is the after-reallocation head-to-head (averaged separately, never mixed with first choices).
    rcv_stage: Mapped[str | None] = mapped_column(String, nullable=True)

    race: Mapped["Race"] = relationship(back_populates="polls")
    responses: Mapped[list["PollResponse"]] = relationship(back_populates="poll")


class PollResponse(Base):
    __tablename__ = "poll_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    poll_id: Mapped[int] = mapped_column(ForeignKey("polls.id"), nullable=False, index=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), nullable=False)
    pct: Mapped[float] = mapped_column(Float, nullable=False)  # 0-1 fraction, same convention as ResultSnapshot.vote_pct

    poll: Mapped["Poll"] = relationship(back_populates="responses")
    candidate: Mapped["Candidate"] = relationship()


class PollSourceRecord(Base):
    """Provenance sidecar for an imported poll (US polling audit, stage 3): which provider's record it came from, its question identity, when this app first and last saw it and a hash of the
    source content. A sidecar rather than columns on `polls`, so no public poll document changes. `revisions` counts how often the same source record came back with different content -- a
    correction signal with an audit trail, never a second independent survey."""

    __tablename__ = "poll_source_records"
    __table_args__ = (Index("ix_poll_source_identity", "provider", "source_id", "context"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String, nullable=False)
    source_id: Mapped[str] = mapped_column(String, nullable=False)
    context: Mapped[str] = mapped_column(String, nullable=False, default="")      # the logical question: category + question id (one poll id can carry several races)
    poll_kind: Mapped[str] = mapped_column(String, nullable=False)                # "race" | "generic" | "topic"
    poll_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_hash: Mapped[str] = mapped_column(String, nullable=False)
    source_posted: Mapped[str | None] = mapped_column(String, nullable=True)      # the provider's own posting string, kept verbatim (its timezone is unverified)
    revisions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class GenericBallotPoll(Base):
    """A national "generic congressional ballot" poll — "would you vote for
    the Democratic or Republican candidate in your district" — not tied to
    any specific race or named candidate, unlike Poll/PollResponse. Same
    real-data-only rule and the same house-effect correction treatment (see
    app/services/polling_service.py), just keyed by party directly instead
    of by Candidate, since a generic-ballot question has no candidates.

    Only ever populated from real, published polls (see
    ingestion/load_generic_ballot_polls.py / ingestion/generic_ballot_polls.csv).
    """

    __tablename__ = "generic_ballot_polls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pollster: Mapped[str] = mapped_column(String, nullable=False)
    field_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    sample_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    population: Mapped[str | None] = mapped_column(String, nullable=True)  # "LV" | "RV" | "A", when reported
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    house_effect_party: Mapped[str | None] = mapped_column(String, nullable=True)
    house_effect_pts: Mapped[float | None] = mapped_column(Float, nullable=True)

    responses: Mapped[list["GenericBallotResponse"]] = relationship(back_populates="poll")


class GenericBallotResponse(Base):
    __tablename__ = "generic_ballot_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    poll_id: Mapped[int] = mapped_column(ForeignKey("generic_ballot_polls.id"), nullable=False, index=True)
    party: Mapped[str] = mapped_column(String, nullable=False)  # "DEM", "REP", or "OTHER" (a pollster's own "someone else"/"not sure" bucket, only when explicitly reported)
    pct: Mapped[float] = mapped_column(Float, nullable=False)  # 0-1 fraction, same convention as PollResponse.pct

    poll: Mapped["GenericBallotPoll"] = relationship(back_populates="responses")


class TopicPoll(Base):
    """A real, sourced poll about a subject that isn't a specific race and
    isn't the two-party generic ballot either — presidential job approval,
    an organization's/movement's favorability among a named subgroup, etc.
    Same real-data-only rule and shape as GenericBallotPoll/Poll, just keyed
    by a free-text `topic` (see TOPIC_LABELS in routes_map.py) and each
    response by a free-text `label` ("Approve"/"Disapprove",
    "Favorable"/"Unfavorable") instead of a fixed party or Candidate.

    Only ever populated from real, published polls (see
    ingestion/load_topic_polls.py / ingestion/topic_polls.csv).
    """

    __tablename__ = "topic_polls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    topic: Mapped[str] = mapped_column(String, nullable=False, index=True)
    pollster: Mapped[str] = mapped_column(String, nullable=False)
    field_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    sample_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    population: Mapped[str | None] = mapped_column(String, nullable=True)  # "LV" | "RV" | "A", when reported
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    house_effect_party: Mapped[str | None] = mapped_column(String, nullable=True)
    house_effect_pts: Mapped[float | None] = mapped_column(Float, nullable=True)

    responses: Mapped[list["TopicPollResponse"]] = relationship(back_populates="poll")


class TopicPollResponse(Base):
    __tablename__ = "topic_poll_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    poll_id: Mapped[int] = mapped_column(ForeignKey("topic_polls.id"), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String, nullable=False)  # e.g. "Approve", "Favorable"
    pct: Mapped[float] = mapped_column(Float, nullable=False)  # 0-1 fraction, same convention as PollResponse.pct

    poll: Mapped["TopicPoll"] = relationship(back_populates="responses")


class PollClose(Base):
    """Local poll-close time for a state (or a timezone region within a split-timezone state).

    Split-timezone states (KY, FL, IN, MI, ND, SD, TX, KS, NE, ...) get multiple rows per
    election_date, one per timezone region, distinguished by `region_label` and `timezone`.
    Always store the *local* close time + explicit IANA tzinfo; convert to ET at render time.
    """

    __tablename__ = "poll_closes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False, index=True)
    election_date: Mapped[date] = mapped_column(Date, nullable=False)
    local_close_time: Mapped[time] = mapped_column(Time, nullable=False)
    timezone: Mapped[str] = mapped_column(String, nullable=False)  # IANA tz id, e.g. "America/New_York"
    region_label: Mapped[str | None] = mapped_column(String, nullable=True)  # e.g. "Eastern KY" for split states
    notes: Mapped[str | None] = mapped_column(String, nullable=True)  # source citation / caveats
    # A real, sourced per-state fact (cited in `notes`/the CSV's source_url):
    # does this state's own election officials publish raw vote counts as
    # each timezone region's own polls close (True — confirmed for Kentucky,
    # moderate confidence for Texas), or hold ALL results, statewide, until
    # the LAST region has closed (False — confirmed for FL/MI/SD/ID/OR, and
    # the historically standard practice generally, adopted after the
    # 1980/2000 elections to avoid early results affecting turnout in a
    # still-voting part of the same state)? Only meaningful when this state
    # has more than one PollClose row for the same election_date — moot
    # otherwise. Defaults to False (wait for the whole state) for any state
    # without a real citation confirming otherwise, since that's both the
    # majority-confirmed and the historically standard behavior — never
    # defaults to True (progressive) without a real source; see calendar_
    # service.py's effective_poll_close_et for how this is actually used.
    # Same value repeated on every region-row for a given state/election_date
    # (it's a per-state fact, but this model has no natural state-level row
    # to hang it on instead — see PollClose's own docstring above).
    reports_progressively: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    state: Mapped["State"] = relationship(back_populates="poll_closes")


class Headline(Base):
    """A real, cited election-news headline (candidate drops out/enters,
    controversy, etc.) for the site-wide ticker.

    Editorial curation, not a live news feed — there's no news API wired
    into this app, so these are hand-added (see ingestion/headlines.csv /
    ingestion/load_headlines.py) from real reporting, each with its own
    source_url, the same way Office.is_key_race is curated from
    ingestion/key_races.csv rather than derived automatically.

    country distinguishes the US midterm-cycle headlines the (US-scoped)
    ticker has always shown from the real international election headlines
    added for the World Map's own ticker (see ticker_service.py's
    build_ticker_items vs. build_world_ticker_items) — the US ticker filters
    to country == "United States" so the two scopes never bleed into each
    other; the world ticker shows every country, the US included.
    """

    __tablename__ = "headlines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    headline: Mapped[str] = mapped_column(String, nullable=False)
    published_at: Mapped[date] = mapped_column(Date, nullable=False)
    source_name: Mapped[str] = mapped_column(String, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    country: Mapped[str] = mapped_column(String, nullable=False, default="United States")
    # Optional tagging for context/display — not a hard FK, since a
    # national-level headline (e.g. "House majority outlook shifts") has no
    # single state/office to point at. Only ever set for country ==
    # "United States" rows -- a foreign headline has no US state/office.
    state_abbr: Mapped[str | None] = mapped_column(String(2), nullable=True)
    office_type: Mapped[OfficeType | None] = mapped_column(Enum(OfficeType), nullable=True)


class ClarityElection(Base):
    """Which Clarity Elections (results.enr.clarityelections.com) election ID
    currently backs a state's live results, for app/services/clarity_client.py.

    Config, not election data — same category as PollClose. A state simply
    absent from this table means "not covered yet" (ClarityResultsProvider
    returns no data for it, same as before this provider existed). The
    election_id is per-cycle and not documented anywhere — it has to be
    found and verified by hand (or a research pass) close to each election,
    see ingestion/clarity_elections.csv.
    """

    __tablename__ = "clarity_elections"

    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), primary_key=True)
    election_id: Mapped[str] = mapped_column(String, nullable=False)
    # Usually the state's own postal abbreviation (Clarity's URL path segment);
    # a column rather than always deriving it from State.abbr in case a future
    # county-run instance needs a different path segment.
    site_code: Mapped[str] = mapped_column(String, nullable=False)
    last_verified: Mapped[date] = mapped_column(Date, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(String, nullable=True)

    state: Mapped["State"] = relationship()


class ClarityCountyElection(Base):
    """Per-county Clarity config for a state with no unified statewide feed
    (e.g. Michigan, where each county runs its own independent Clarity
    account) — app/services/results_provider.py's Michigan provider sums
    across whatever counties have a row here, and only those counties;
    every other county in the state is a disclosed, real gap (no fabricated
    statewide total), not silently treated as zero.
    """

    __tablename__ = "clarity_county_elections"

    county_fips: Mapped[str] = mapped_column(ForeignKey("counties.fips"), primary_key=True)
    site_code: Mapped[str] = mapped_column(String, nullable=False)
    election_id: Mapped[str] = mapped_column(String, nullable=False)
    last_verified: Mapped[date] = mapped_column(Date, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(String, nullable=True)

    county: Mapped["County"] = relationship()


class EnhancedVotingElection(Base):
    """Which Enhanced Voting (app.enhancedvoting.com-family) election backs
    a state's live results, for app/services/enhanced_voting_client.py.
    Same config-not-election-data category as ClarityElection.

    Unlike Clarity (one election per state), a state can run multiple
    concurrent partisan primaries on the same night, each a separate
    Enhanced Voting "election" with its own identifier (e.g. Virginia's
    2026 Republican and Democratic Senate primaries are two different
    elections on the same site) — so this has an autoincrement id rather
    than state_fips as the primary key, and `party` optionally scopes a row
    to one party's primary so a Race can be matched to the right one.
    """

    __tablename__ = "enhanced_voting_elections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False)
    base_url: Mapped[str] = mapped_column(String, nullable=False)
    # The site's own election identifier — a human-readable slug (Virginia:
    # "2026-August-Republican-Primary") or a plain date (Washington:
    # "20260804"); never guessed, always taken from a real, live-verified URL.
    election_id: Mapped[str] = mapped_column(String, nullable=False)
    party: Mapped[str | None] = mapped_column(String, nullable=True)
    last_verified: Mapped[date] = mapped_column(Date, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(String, nullable=True)

    state: Mapped["State"] = relationship()


class StatePrimaryType(Base):
    """How a state administers its primaries — real, sourced, roughly-static
    per state (see PrimaryType). Used by turnout_service.py to decide
    whether a projected primary turnout should be capped by registered-
    party-member counts; a state absent from this table just means that
    cap never applies for it (not "assume open"), same disclosed-gap
    convention as every other config table in this app.
    """

    __tablename__ = "state_primary_types"

    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), primary_key=True)
    primary_type: Mapped[PrimaryType] = mapped_column(Enum(PrimaryType), nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(String, nullable=True)
    last_verified: Mapped[date] = mapped_column(Date, nullable=False)

    state: Mapped["State"] = relationship()


class HistoricalTurnout(Base):
    """Real, sourced total ballots cast in a past state election — input
    data for turnout_service.py's pre-election "expected votes left"
    projection on races with zero votes counted yet, never displayed
    directly. `party` is nullable: a GENERAL total or a genuine blanket-
    primary total isn't party-scoped, but an ordinary primary's real
    turnout figure is (and must match `Race.party`'s own "DEM"/"REP"
    convention to join cleanly against it).
    """

    __tablename__ = "historical_turnout"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False, index=True)
    election_type: Mapped[ElectionType] = mapped_column(Enum(ElectionType), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    party: Mapped[str | None] = mapped_column(String, nullable=True)
    turnout_votes: Mapped[int] = mapped_column(Integer, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)
    notes: Mapped[str | None] = mapped_column(String, nullable=True)

    state: Mapped["State"] = relationship()


class RegisteredVotersByParty(Base):
    """Real, sourced registered-voter counts by party — only meaningful (and
    only ever populated) for CLOSED/SEMI_CLOSED states, the ones that
    actually publish registration-by-party. Used as a sanity *cap* on a
    projected closed-primary turnout (never as the projection's basis by
    itself — most eligible voters don't vote in any given primary, so
    eligible-pool size alone is a poor turnout predictor).
    """

    __tablename__ = "registered_voters_by_party"

    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), primary_key=True)
    party: Mapped[str] = mapped_column(String, primary_key=True)
    registered_count: Mapped[int] = mapped_column(Integer, nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False)

    state: Mapped["State"] = relationship()
