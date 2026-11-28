"""Client for Alaska's official 2026 Primary Election Night Reporting feed
(elections.alaska.gov/enr26/) -- a custom state system, not Clarity.

Reverse-engineered against the live page's own includes/map.js (no official
API docs exist): the page fetches results/statewide.js, a JSON file
(despite the .js extension) shaped as:
  {contestNames: [...], candidateNames: [...], certified: bool,
   totals: [{n: contestIndex, p: totalPrecincts, r: precinctsReporting,
             c: [{n: candidateIndex, t: votes}, ...]}, ...], ...}
`n` fields are indices into the *global* contestNames/candidateNames
arrays -- confirmed against map.js's own getContestByName/rendering code
(electionResults.contestNames[contests[i].n], candidateNames[candidates[i].n]),
not guessed. Ballot measures live in the same feed but are outside this
module's scope and are skipped.

Real Alaska State House races (OfficeType.STATE_HOUSE) are ALSO carried in
this same feed -- confirmed live 2026-09: exactly 40 "House District N"
contests (N=1..40), each already a real, complete, standalone contest (its
own real candidate roster + vote totals), unlike the statewide Senate/
House/Governor contests above, which need the separate precinct CSV below
to attribute a real per-district breakdown of ONE shared statewide race.
See state_house_contests.

Pure functions only -- no ResultsProvider/DB dependency, matching the
clarity_client.py/kansas_client.py convention. See
app/services/results_provider.py's AlaskaResultsProvider for the adapter.
"""
from __future__ import annotations

import csv
import io
import re
import ssl
from pathlib import Path
from dataclasses import dataclass

import httpx

from app.models.election import OfficeType

BASE_URL = "https://elections.alaska.gov/enr26"
# The November 3, 2026 general election's own Election Night Reporting: same map software and the same results/statewide.js shape as the primary's
# (confirmed live 2026-11-04: 40 "House District N" contests, the senate districts, ballot measures and court retentions), at its own path.
GENERAL_BASE_URL = "https://www.elections.alaska.gov/enr/26GENR"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

# elections.alaska.gov's server sends its leaf certificate WITHOUT the issuing intermediate (GlobalSign GCC R46 OV TLS CA 2025), which browsers fetch on their own (AIA) but Python's
# TLS stack does not -- every request failed CERTIFICATE_VERIFY_FAILED. That public intermediate, taken from the certificate's own "CA Issuers" URL
# (http://secure.globalsign.com/cacert/gsgccr46ovtlsca2025.crt), is added to the normal trust store for THIS client only; verification stays on.
_INTERMEDIATE_PEM = Path(__file__).parent / "certs" / "globalsign_gcc_r46_ov_tls_ca_2025.pem"


def ssl_context() -> ssl.SSLContext:
    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    context.load_verify_locations(cafile=str(_INTERMEDIATE_PEM))
    return context

# Alaska's blanket top-four primary puts every party on one contest per
# office -- exact contest names verified live 2026-08-17, not guessed.
_CONTEST_NAME_TO_OFFICE: dict[str, OfficeType] = {
    "U.S. Senator": OfficeType.SENATE,
    "U.S. Representative": OfficeType.HOUSE,
    "Governor / Lieutenant Governor": OfficeType.GOVERNOR,
}

_PARTY_SUFFIX_RE = re.compile(r"\s*\([^()]*\)\s*$")
_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}


def is_supported_office(office_type: OfficeType) -> bool:
    return office_type in _CONTEST_NAME_TO_OFFICE.values()


@dataclass(frozen=True)
class AlaskaChoiceResult:
    """One candidate's tally within a single Alaska ENR contest, before
    matching the raw ENR name to this app's Candidate rows."""

    raw_name: str  # e.g. "Sullivan, Dan S. (REP)" or "Begich/Hnilicka (DEM)"
    votes: int


@dataclass(frozen=True)
class AlaskaContest:
    office_type: OfficeType
    pct_reporting: float  # 0-1 fraction of precincts reporting
    is_certified: bool
    choices: list[AlaskaChoiceResult]


async def fetch_statewide(client: httpx.AsyncClient, general: bool = False) -> dict:
    resp = await client.get(f"{GENERAL_BASE_URL if general else BASE_URL}/results/statewide.js", headers=HEADERS)
    resp.raise_for_status()
    return resp.json()


def contests_for_office(data: dict) -> list[AlaskaContest]:
    """Extract the statewide federal/gubernatorial contests this app
    tracks from the full ENR feed (which also carries state-legislature
    districts and ballot measures, not in scope here)."""
    contest_names = data.get("contestNames") or []
    candidate_names = data.get("candidateNames") or []
    certified = bool(data.get("certified", False))

    results = []
    for total in data.get("totals") or []:
        name = contest_names[total["n"]]
        office_type = _CONTEST_NAME_TO_OFFICE.get(name)
        if office_type is None:
            continue

        total_precincts = total.get("p") or 0
        precincts_reporting = total.get("r") or 0
        pct_reporting = (precincts_reporting / total_precincts) if total_precincts else 0.0

        choices = [
            AlaskaChoiceResult(raw_name=candidate_names[c["n"]], votes=int(c.get("t") or 0))
            for c in total.get("c") or []
        ]
        results.append(AlaskaContest(
            office_type=office_type,
            pct_reporting=pct_reporting,
            is_certified=certified,
            choices=choices,
        ))
    return results


_STATE_HOUSE_CONTEST_RE = re.compile(r"^House District (\d+)$")


def state_house_contests(data: dict) -> dict[str, AlaskaContest]:
    """Real per-district Alaska State House contests, straight from the
    same statewide.js feed contests_for_office reads -- each "House
    District N" entry is ALREADY one real, complete, standalone contest
    (its own real candidates/votes), unlike the statewide contests above,
    so no precinct-level aggregation is needed here at all. Returns
    {district_number ("1".."40"): AlaskaContest}, keyed to match
    AlaskaHouseDistrict.district_number directly."""
    contest_names = data.get("contestNames") or []
    candidate_names = data.get("candidateNames") or []
    certified = bool(data.get("certified", False))

    results: dict[str, AlaskaContest] = {}
    for total in data.get("totals") or []:
        name = contest_names[total["n"]]
        m = _STATE_HOUSE_CONTEST_RE.match(name)
        if not m:
            continue
        # AlaskaHouseDistrict.district_number is real, zero-padded "01"..
        # "40" (matching Alaska's own precinct-id scheme -- see that
        # model's own docstring); the ENR feed's own contest name ("House
        # District 1", not "House District 01") isn't, so this is the one
        # real reformatting needed to key results to it directly.
        district_number = m.group(1).zfill(2)

        total_precincts = total.get("p") or 0
        precincts_reporting = total.get("r") or 0
        pct_reporting = (precincts_reporting / total_precincts) if total_precincts else 0.0

        choices = [
            AlaskaChoiceResult(raw_name=candidate_names[c["n"]], votes=int(c.get("t") or 0))
            for c in total.get("c") or []
        ]
        results[district_number] = AlaskaContest(
            office_type=OfficeType.STATE_HOUSE,
            pct_reporting=pct_reporting,
            is_certified=certified,
            choices=choices,
        )
    return results


# ---------- per-precinct results, aggregated up to real State House Districts ----------
#
# statewide.js (above) has no geographic breakdown at all -- every
# geographic figure in this app comes from a SEPARATE real source:
# elections.alaska.gov's own per-precinct results CSV (precinctReportUrl in
# results/precincts.js, confirmed live 2026-08-18:
# https://www.elections.alaska.gov/enr26/results/GA_ENR_Precinct_State_of_Alaska.csv).
#
# Real, verified live 2026-08-19: every row's own Pct_Id already directly
# encodes its real Alaska State House District as a 2-digit prefix before a
# hyphen (e.g. "01-600" is District 1's precinct 600) -- confirmed against
# every precinct id this module has seen. This is Alaska's OWN real ballot-
# administration geography (not a borough), so live 2026 Senate/House/
# Governor results are attributed to AlaskaHouseDistrict.district_number
# (see that model's docstring), NOT to County -- Alaska's boroughs/census
# areas stay in County only for Margin Maps' separately-sourced historical
# shading. Per CLAUDE.md's real-id-scheme rule ("directly when the source's
# own id scheme already encodes the FIPS suffix"), this needs no geometric
# point-in-polygon matching at all, unlike the borough attribution this
# module used before -- it also naturally resolves the district-level
# absentee/overseas rows (a bare "01".."40", Precinct_name "District N -
# Absentee") that geometry could never attribute to one borough: those rows
# already ARE a real, complete district number, just with no single
# precinct geometry underneath them.
_PRECINCT_NAME_DISTRICT_RE = re.compile(r"^District\s+(\d{1,2})\b", re.IGNORECASE)


def _district_number(pct_id: str, precinct_name: str = "") -> str | None:
    """The real State House District a row belongs to ("01".."40"), else None.

    Election-day precincts carry it as a 2-digit id prefix ("01-600"). The 2026 GENERAL file adds the district-level rows too, in two shapes the primary's file never had (confirmed live
    2026-11-04 against the 2026 general ENR file): ABSENTEE rows with a 1-digit id ("1-1", "5-3") and EARLY VOTING rows with a BLANK id whose district is only in the row's name
    ("District 7 - Early Voting") -- 47,670 of the 65,112 Senate votes counted that night, all of which were dropped. A number outside 1-40 (a statewide/federal bucket) is no district."""
    m = re.match(r"^(\d{1,2})(?:-|$)", pct_id.strip())
    if m is None:
        m = _PRECINCT_NAME_DISTRICT_RE.match(precinct_name.strip())
    if m is None:
        return None
    number = int(m.group(1))
    return f"{number:02d}" if 1 <= number <= 40 else None


@dataclass(frozen=True)
class PrecinctChoiceRow:
    pct_id: str
    district_number: str | None  # real AlaskaHouseDistrict.district_number, or None if unparseable
    contest_title: str
    raw_name: str
    votes: int
    reporting: bool  # this precinct's own Reporting_flag
    # This precinct's own real registered-voter count and real ballots
    # counted so far -- same value repeated on every candidate row for this
    # precinct+contest (not just this one candidate's own votes). See
    # district_turnout: used as a real, working alternative to Reporting_flag,
    # which is confirmed live (2026-08-20) to sit at "0" for every single
    # precinct across all 54 contests on the ballot -- a real quirk in
    # Alaska's own feed this cycle, not something this module can read
    # around, so precinct-level "done counting" status is never inferred
    # from Reporting_flag here.
    reg_voters: int
    total_ballots: int


async def fetch_precinct_csv(client: httpx.AsyncClient, general: bool = False) -> str:
    resp = await client.get(
        f"{GENERAL_BASE_URL}/results/GA_ENR_Precinct_State_of_Alaska.csv" if general
        else "https://www.elections.alaska.gov/enr26/results/GA_ENR_Precinct_State_of_Alaska.csv", headers=HEADERS
    )
    resp.raise_for_status()
    return resp.text


def parse_precinct_csv(csv_text: str) -> list[PrecinctChoiceRow]:
    """Every real per-precinct candidate row for a tracked office, with its
    real house-district attribution (None only for a Pct_Id this module
    can't parse at all -- see _district_number). Skips state-legislature/
    ballot-measure rows the same way contests_for_office does, via the same
    contest-name keyword table."""
    reader = csv.DictReader(io.StringIO(csv_text))
    rows = []
    for row in reader:
        contest_title = (row.get("Contest_title") or "").strip()
        if contest_title not in _CONTEST_NAME_TO_OFFICE:
            continue
        precinct_name = (row.get("Precinct_name") or "").strip()
        pct_id = (row.get("Pct_Id") or "").strip()
        if not pct_id:
            pct_id = precinct_name        # a district-level row with no id of its own ("District 7 - Early Voting"): its name identifies it
            if not pct_id:
                continue
        votes_text = (row.get("total_votes") or "0").strip()
        votes = int(votes_text) if votes_text.lstrip("-").isdigit() else 0
        reg_voters_text = (row.get("Reg_voters") or "0").strip()
        total_ballots_text = (row.get("total_ballots") or "0").strip()
        rows.append(PrecinctChoiceRow(
            pct_id=pct_id,
            district_number=_district_number(pct_id, precinct_name),
            contest_title=contest_title,
            raw_name=(row.get("candidate_name") or "").strip(),
            votes=votes,
            reporting=(row.get("Reporting_flag") or "0").strip() == "1",
            reg_voters=int(reg_voters_text) if reg_voters_text.isdigit() else 0,
            total_ballots=int(total_ballots_text) if total_ballots_text.isdigit() else 0,
        ))
    return rows


def district_choice_results(rows: list[PrecinctChoiceRow], office_type: OfficeType) -> dict[str, list[AlaskaChoiceResult]]:
    """{district_number: [AlaskaChoiceResult, ...]} for one office, summing
    every matched precinct's votes per candidate within that district. A row
    with no parseable district_number is simply excluded here -- its real
    votes are still reflected in the statewide total (see module docstring),
    just not attributable to one district."""
    contest_names = {name for name, ot in _CONTEST_NAME_TO_OFFICE.items() if ot == office_type}
    totals: dict[str, dict[str, int]] = {}
    for row in rows:
        if row.contest_title not in contest_names or row.district_number is None:
            continue
        by_candidate = totals.setdefault(row.district_number, {})
        by_candidate[row.raw_name] = by_candidate.get(row.raw_name, 0) + row.votes
    return {
        district_number: [AlaskaChoiceResult(raw_name=name, votes=votes) for name, votes in by_candidate.items()]
        for district_number, by_candidate in totals.items()
    }


def district_pct_reporting(rows: list[PrecinctChoiceRow], office_type: OfficeType) -> dict[str, float]:
    """{district_number: fraction of that district's OWN precincts (for this
    office) with Reporting_flag=1} -- a real per-district figure, same
    "don't blend everyone into one statewide number" reasoning as Florida's
    pct_reporting_by_county. Precinct identity (not just row count) is what
    matters -- one candidate's row and another's for the same precinct must
    not double-count that precinct's reporting status."""
    contest_names = {name for name, ot in _CONTEST_NAME_TO_OFFICE.items() if ot == office_type}
    precincts_by_district: dict[str, dict[str, bool]] = {}
    for row in rows:
        if row.contest_title not in contest_names or row.district_number is None:
            continue
        seen = precincts_by_district.setdefault(row.district_number, {})
        seen[row.pct_id] = seen.get(row.pct_id, False) or row.reporting
    return {
        district_number: (sum(1 for r in reported.values() if r) / len(reported)) if reported else 0.0
        for district_number, reported in precincts_by_district.items()
    }


@dataclass(frozen=True)
class DistrictTurnout:
    ballots_counted: int  # real total_ballots summed across this district's real precincts
    registered_voters: int  # real Reg_voters summed the same way
    turnout_pct: float | None  # ballots_counted / registered_voters -- None if registered_voters is 0


def district_turnout(rows: list[PrecinctChoiceRow], office_type: OfficeType) -> dict[str, DistrictTurnout]:
    """{district_number: real turnout-so-far for this office} -- a REAL,
    working alternative to Reporting_flag-based completion (see
    PrecinctChoiceRow's docstring: that field is confirmed live to never
    read "1" anywhere in Alaska's current feed, for any precinct or any
    contest, so it cannot answer "how much of this district is counted").

    This is a real turnout-rate proxy (real ballots counted so far, out of
    real registered voters), NOT a literal completion percentage --
    turnout is never 100% of registered voters even once counting genuinely
    finishes, so this should always be labeled "turnout so far", never
    "percent counted"/"percent reporting", to avoid implying a false sense
    of completion. Reg_voters cross-checked live (2026-08-20) against this
    app's own separately-sourced district voter-registration totals (see
    AlaskaHouseDistrictVoterRegistration) -- summed per-precinct values land
    within roughly 0.2% of the state's own separately-published district
    totals, confirming this column is real and reliable.

    Precinct identity (not row count) is what matters here too -- one
    candidate's row and another's for the same precinct carry the identical
    real Reg_voters/total_ballots value, so only counted once per precinct.
    """
    contest_names = {name for name, ot in _CONTEST_NAME_TO_OFFICE.items() if ot == office_type}
    precincts_by_district: dict[str, dict[str, tuple[int, int]]] = {}
    for row in rows:
        if row.contest_title not in contest_names or row.district_number is None:
            continue
        seen = precincts_by_district.setdefault(row.district_number, {})
        seen[row.pct_id] = (row.reg_voters, row.total_ballots)

    result: dict[str, DistrictTurnout] = {}
    for district_number, precincts in precincts_by_district.items():
        registered_voters = sum(reg for reg, _ in precincts.values())
        ballots_counted = sum(ballots for _, ballots in precincts.values())
        turnout_pct = (ballots_counted / registered_voters) if registered_voters > 0 else None
        result[district_number] = DistrictTurnout(
            ballots_counted=ballots_counted, registered_voters=registered_voters, turnout_pct=turnout_pct,
        )
    return result


@dataclass(frozen=True)
class DistrictExpectedVoteCounted:
    expected_votes: float  # this district's real apportioned share of the statewide expected-turnout figure
    pct_counted: float | None  # ballots_counted / expected_votes -- None if expected_votes is 0


def expected_vote_counted(
    turnout_by_district: dict[str, DistrictTurnout], expected_statewide_votes: int
) -> dict[str, DistrictExpectedVoteCounted]:
    """{district_number: real expected-vote-counted estimate for this
    office}, apportioning a real, comparable-election statewide expected-
    turnout figure (see app/services/turnout_service.
    project_expected_turnout_for_race -- the same real 2022-baseline
    projection this app already uses for "expected votes left" elsewhere)
    across districts proportionally to each district's own real current
    registered-voter share.

    This is the intended completion metric (approaches, and can exceed,
    100% as real counting finishes) -- unlike district_turnout's own
    turnout_pct (ballots ÷ registered voters), which never reaches 100%
    even once counting genuinely finishes. The apportionment itself is a
    real, disclosed estimate too: no real PER-DISTRICT 2022 baseline
    exists in this app, so the one real statewide figure is split by each
    district's real share of CURRENT registered voters -- the best real
    basis available, not a per-district historical figure. A district can
    legitimately end up over 100% if its real turnout this cycle exceeds
    what the statewide comparison year would predict for its share --
    that's a real possible outcome, not a bug, and callers should never
    clip it.
    """
    statewide_registered = sum(t.registered_voters for t in turnout_by_district.values())
    result: dict[str, DistrictExpectedVoteCounted] = {}
    for district_number, t in turnout_by_district.items():
        if statewide_registered <= 0 or t.registered_voters <= 0:
            result[district_number] = DistrictExpectedVoteCounted(expected_votes=0.0, pct_counted=None)
            continue
        expected_votes = expected_statewide_votes * (t.registered_voters / statewide_registered)
        pct_counted = (t.ballots_counted / expected_votes) if expected_votes > 0 else None
        result[district_number] = DistrictExpectedVoteCounted(expected_votes=expected_votes, pct_counted=pct_counted)
    return result


def _strip_party(raw_name: str) -> str:
    return _PARTY_SUFFIX_RE.sub("", raw_name).strip()


# Real party codes seen live across every one of Alaska's real 40 House
# District primary contests (confirmed live 2026-09, not a guessed/
# exhaustive list of every code Alaska could ever use) -- REP/DEM/LIB
# pass through as this app's own existing standard codes; NON/UND (two
# real distinct raw codes, both meaning "no party affiliation declared")
# both map to this app's own existing "IND" code, matching how this same
# state's own already-seeded Senate/Governor/House candidates handle the
# identical real distinction (confirmed against this app's own existing
# Candidate rows for the 2026 US Senate primary, which already carry this
# exact real mapping).
_PARTY_CODE_MAP: dict[str, str] = {
    "REP": "REP",
    "DEM": "DEM",
    "LIB": "LIB",
    "GRN": "GRN",
    "NON": "IND",
    "UND": "IND",
}


def format_candidate_party(raw_name: str) -> str | None:
    """This candidate's real party, from the same trailing "(CODE)" suffix
    match_candidate/​_strip_party already parse -- None if the raw name has
    no such suffix at all (never guessed)."""
    m = re.search(r"\(([A-Z]+)\)\s*$", raw_name)
    if not m:
        return None
    code = m.group(1)
    return _PARTY_CODE_MAP.get(code, code)


def format_candidate_name(raw_name: str) -> str:
    """Reformats one real ENR name ("Last, First Middle Suffix") into this
    app's own "First [Middle] Last [Suffix]" display convention (see
    match_candidate's own docstring for the two real raw shapes seen
    live). Drops a quoted nickname (e.g. "Hafner, Carol \"Kitty\"" becomes
    "Carol Hafner") -- this app shows a candidate's own real given name
    here, not an informal one. A ticket-format name ("GovLast/LtGovLast",
    Governor races only, no first name given at all) is returned
    unchanged -- reformatting it isn't well-defined, and this function's
    own real caller (State House candidate seeding) never sees that shape
    in the first place."""
    cleaned = _strip_party(raw_name)
    if "/" in cleaned:
        return cleaned
    last_part, _, first_part = cleaned.partition(",")
    last_part = last_part.strip()
    first_part = re.sub(r'"[^"]*"', "", first_part)
    first_part = re.sub(r"\s+", " ", first_part).strip()
    return f"{first_part} {last_part}".strip()


def _last_name_key(name: str) -> str:
    """Best-effort surname for matching -- strips a trailing generational
    suffix (this app's Candidate names are "First [Middle] Last [Suffix]",
    e.g. "Nick Begich III") before taking the final token."""
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    while words and words[-1].strip(".").lower() in _SUFFIX_WORDS:
        words.pop()
    return words[-1].lower() if words else ""


def match_candidate(raw_name: str, db_candidates: list) -> object | None:
    """Match one Alaska ENR candidate entry to a Candidate row already
    loaded for this race (each must expose a `.name` attribute).

    Two raw_name shapes seen live: "Last, First Middle Suffix" for
    Senate/House, and "GovLast/LtGovLast" ticket format for Governor (no
    first name given at all -- surname-only matching is the only option
    there). Never guesses across an ambiguous surname match: falls back to
    first-name or quoted-nickname disambiguation, and returns None (the
    candidate is simply omitted from results, same as every other
    no-fabrication fallback in this app) if that still doesn't resolve to
    exactly one row.
    """
    cleaned = _strip_party(raw_name)

    if "/" in cleaned:
        surname_key = cleaned.split("/", 1)[0].strip().lower()
        first_token = nickname = None
    else:
        last_part, _, first_part = cleaned.partition(",")
        surname_key = last_part.strip().lower()
        first_part = first_part.strip()
        nickname_match = re.search(r'"([^"]+)"', first_part)
        nickname = nickname_match.group(1).lower() if nickname_match else None
        first_token = first_part.split()[0].lower() if first_part.split() else None

    surname_words = surname_key.split()

    def _has_surname(candidate) -> bool:
        if _last_name_key(candidate.name) == surname_key:
            return True
        # A multi-word surname ("St. Clair", "Van Dyke", "De La Cruz"): the ENR's whole surname is the END of the candidate's name, on word boundaries.
        words = [w.lower() for w in candidate.name.split()]
        while words and words[-1].strip(".") in _SUFFIX_WORDS:
            words.pop()
        return len(surname_words) > 1 and words[-len(surname_words):] == surname_words

    matches = [c for c in db_candidates if _has_surname(c)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) <= 1:
        return None

    if first_token:
        narrowed = [c for c in matches if c.name.lower().split()[0] == first_token]
        if len(narrowed) == 1:
            return narrowed[0]
    if nickname:
        narrowed = [c for c in matches if nickname in c.name.lower()]
        if len(narrowed) == 1:
            return narrowed[0]
    return None


# ---------- real, live outstanding-ballot count (replaces a static
# historical-turnout guess for "how many real votes are still outstanding") ----------
#
# elections.alaska.gov/research/statistics/ publishes a real, live,
# statically-rendered (no JS/AJAX needed -- confirmed live 2026-08-20: the
# figures are present in the plain HTML response, not injected client-side)
# table of real ballots issued vs. received, broken out by type (By Mail,
# Early Vote, In-Person Absentee, Online Delivery, Questioned, Special
# Needs, By Fax), refreshed regularly ("Table last updated ..." timestamp
# on the page itself) and covering every past AND current real election
# via a <div class="option-element" data-option="{id}"><h3>{Election
# Name}</h3>...<dd>Total Ballots Issued: <em>N</em></dd><dd>Total Ballots
# Received: <em>N</em></dd>...</div> block per election.
#
# This is a categorically better signal than a static prior-comparable-
# year turnout baseline for "how many real votes are still outstanding"
# right now (confirmed live 2026-08-20: 51,959 real ballots issued vs.
# 40,563 received for the 2026 Primary -- 11,396 real ballots genuinely
# not yet even received, let alone counted, closer in kind to how AP's own
# real "Expected Vote" model incorporates live absentee-ballot data rather
# than a fixed historical prior). Matched by the election's own real <h3>
# text (not a hardcoded numeric data-option id, which is assigned per
# cycle and would need re-verifying every election) so this keeps working
# without a code change once a future primary/general cycle's block
# appears on the same page.
STATISTICS_URL = "https://www.elections.alaska.gov/research/statistics/"

_OPTION_ELEMENT_RE = re.compile(
    r'<div class="option-element"[^>]*>\s*<h3>([^<]*)</h3>.*?'
    r'Total Ballots Issued:\s*<em>([\d,]+)</em>.*?'
    r'Total Ballots Received:\s*<em>([\d,]+)</em>',
    re.DOTALL,
)


async def fetch_statistics_html(client: httpx.AsyncClient) -> str:
    resp = await client.get(STATISTICS_URL, headers=HEADERS)
    resp.raise_for_status()
    return resp.text


def outstanding_ballots(html: str, election_label_substring: str) -> int | None:
    """Real ballots issued but not yet received for the one election whose
    own <h3> text contains election_label_substring (case-insensitive) --
    e.g. "2026 Primary". None if that election's real block isn't on the
    page (never guessed/assumed)."""
    needle = election_label_substring.lower()
    for m in _OPTION_ELEMENT_RE.finditer(html):
        label, issued, received = m.groups()
        if needle in label.lower():
            return int(issued.replace(",", "")) - int(received.replace(",", ""))
    return None
