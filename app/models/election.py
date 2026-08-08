"""SQLAlchemy models per the data model in CLAUDE.md.

Nothing in this module seeds actual races, candidates, or results — those are
populated exclusively by the ingestion scripts in ingestion/, sourced from
Ballotpedia/SoS data, never hardcoded here.
"""
import enum
from datetime import date, datetime, time

from sqlalchemy import Boolean, Date, DateTime, Enum, Float, ForeignKey, Integer, String, Time
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class OfficeType(str, enum.Enum):
    SENATE = "SENATE"
    HOUSE = "HOUSE"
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

    def timezone_id_list(self) -> list[str]:
        return [tz.strip() for tz in self.timezone_ids.split(",") if tz.strip()]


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
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    geometry_geojson: Mapped[str | None] = mapped_column(String, nullable=True)  # cached simplified geometry

    state: Mapped["State"] = relationship(back_populates="counties")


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
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False)
    county_fips: Mapped[str | None] = mapped_column(ForeignKey("counties.fips"), nullable=True)
    source_county_fips: Mapped[str] = mapped_column(String, nullable=False)
    office_type: Mapped[HistoricalOfficeType] = mapped_column(Enum(HistoricalOfficeType), nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    race_label: Mapped[str] = mapped_column(String, nullable=False, default="")
    rep_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dem_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    other_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_url: Mapped[str] = mapped_column(String, nullable=False)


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
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False)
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


class Office(Base):
    __tablename__ = "offices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[OfficeType] = mapped_column(Enum(OfficeType), nullable=False)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False)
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

    state: Mapped["State"] = relationship(back_populates="offices")
    races: Mapped[list["Race"]] = relationship(back_populates="office")


class Race(Base):
    __tablename__ = "races"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    office_id: Mapped[int] = mapped_column(ForeignKey("offices.id"), nullable=False)
    election_type: Mapped[ElectionType] = mapped_column(Enum(ElectionType), nullable=False)
    party: Mapped[str | None] = mapped_column(String, nullable=True)  # set for closed primaries
    election_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[RaceStatus] = mapped_column(Enum(RaceStatus), nullable=False, default=RaceStatus.UPCOMING)
    # A runoff is modeled as its own Race (own date, own candidates who
    # advanced, own results) rather than folded into the first-round
    # primary's row, so the UI can list/select them separately.
    is_runoff: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # True only for a race actually decided by ranked-choice tabulation
    # rounds (in this app's data: Maine's primaries, when no candidate wins
    # a first-choice majority) — gates whether results are shown as a single
    # statewide tally or as ResultSnapshot.round_number-keyed RCV rounds.
    is_rcv: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    office: Mapped["Office"] = relationship(back_populates="races")
    candidates: Mapped[list["Candidate"]] = relationship(back_populates="race")
    results: Mapped[list["ResultSnapshot"]] = relationship(back_populates="race")
    polls: Mapped[list["Poll"]] = relationship(back_populates="race")


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    party: Mapped[str] = mapped_column(String, nullable=False)
    incumbent: Mapped[bool] = mapped_column(Boolean, default=False)
    # True once a sourced update says this candidate has dropped out. Kept
    # separate from deleting the row so a withdrawal is a visible, reversible
    # state change (re-editable via the same CSV/derivation pipeline) rather
    # than silently erasing the fact they were ever on the ballot.
    withdrawn: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Nullable: only ever set from a real sourced photo (Wikipedia/Wikimedia
    # Commons infobox images, resolved to a direct file URL) — never
    # generated or guessed. Left null rather than a placeholder/generic
    # silhouette when no sourced photo has been found yet.
    photo_url: Mapped[str | None] = mapped_column(String, nullable=True)

    race: Mapped["Race"] = relationship(back_populates="candidates")
    results: Mapped[list["ResultSnapshot"]] = relationship(back_populates="candidate")


class ResultSnapshot(Base):
    __tablename__ = "result_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), nullable=False)
    # Null => statewide/district-level total. Populated => county-level drill-down row.
    county_fips: Mapped[str | None] = mapped_column(ForeignKey("counties.fips"), nullable=True)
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

    race: Mapped["Race"] = relationship(back_populates="results")
    candidate: Mapped["Candidate"] = relationship(back_populates="results")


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
    race_id: Mapped[int] = mapped_column(ForeignKey("races.id"), nullable=False)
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

    race: Mapped["Race"] = relationship(back_populates="polls")
    responses: Mapped[list["PollResponse"]] = relationship(back_populates="poll")


class PollResponse(Base):
    __tablename__ = "poll_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    poll_id: Mapped[int] = mapped_column(ForeignKey("polls.id"), nullable=False)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), nullable=False)
    pct: Mapped[float] = mapped_column(Float, nullable=False)  # 0-1 fraction, same convention as ResultSnapshot.vote_pct

    poll: Mapped["Poll"] = relationship(back_populates="responses")
    candidate: Mapped["Candidate"] = relationship()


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
    poll_id: Mapped[int] = mapped_column(ForeignKey("generic_ballot_polls.id"), nullable=False)
    party: Mapped[str] = mapped_column(String, nullable=False)  # "DEM" or "REP"
    pct: Mapped[float] = mapped_column(Float, nullable=False)  # 0-1 fraction, same convention as PollResponse.pct

    poll: Mapped["GenericBallotPoll"] = relationship(back_populates="responses")


class PollClose(Base):
    """Local poll-close time for a state (or a timezone region within a split-timezone state).

    Split-timezone states (KY, FL, IN, MI, ND, SD, TX, KS, NE, ...) get multiple rows per
    election_date, one per timezone region, distinguished by `region_label` and `timezone`.
    Always store the *local* close time + explicit IANA tzinfo; convert to ET at render time.
    """

    __tablename__ = "poll_closes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False)
    election_date: Mapped[date] = mapped_column(Date, nullable=False)
    local_close_time: Mapped[time] = mapped_column(Time, nullable=False)
    timezone: Mapped[str] = mapped_column(String, nullable=False)  # IANA tz id, e.g. "America/New_York"
    region_label: Mapped[str | None] = mapped_column(String, nullable=True)  # e.g. "Eastern KY" for split states
    notes: Mapped[str | None] = mapped_column(String, nullable=True)  # source citation / caveats

    state: Mapped["State"] = relationship(back_populates="poll_closes")


class Headline(Base):
    """A real, cited election-news headline (candidate drops out/enters,
    controversy, etc.) for the site-wide ticker.

    Editorial curation, not a live news feed — there's no news API wired
    into this app, so these are hand-added (see ingestion/headlines.csv /
    ingestion/load_headlines.py) from real reporting, each with its own
    source_url, the same way Office.is_key_race is curated from
    ingestion/key_races.csv rather than derived automatically.
    """

    __tablename__ = "headlines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    headline: Mapped[str] = mapped_column(String, nullable=False)
    published_at: Mapped[date] = mapped_column(Date, nullable=False)
    source_name: Mapped[str] = mapped_column(String, nullable=False)
    source_url: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    # Optional tagging for context/display — not a hard FK, since a
    # national-level headline (e.g. "House majority outlook shifts") has no
    # single state/office to point at.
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
    state_fips: Mapped[str] = mapped_column(ForeignKey("states.fips"), nullable=False)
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
