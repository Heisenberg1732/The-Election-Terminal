"""Client for NBC News's real, live election-results API
(nbcnews.com/firecracker) -- the same feed already used elsewhere in this
project to source real candidate headshots (Candidate.photo_url values
under media-cldnry.s-nbcnews.com/.../firecracker/... come from here).

Confirmed live 2026-08-19 (2026 primary season): each state+office has its
own real results page at
  https://www.nbcnews.com/firecracker/api/v2/state-results/
    {season-slug}/{state-slug}-{office-slug}-results
returning real, live per-candidate data under races[0].summary.candidates[]
(Senate/Governor/Attorney General/Secretary of State), including each
candidate's own real, live `votes` count. The same response also carries a
real editorial call signal (`isWinner`/`callStatus`) -- deliberately never
read anywhere in this app (see app/services/nbc_call_service.py and
ap_style_call_service.py, which use only the real vote counts, as one
independent data-quality cross-check on this app's own statistical
projection, never NBC's own editorial judgment).

House races are the one exception to the single-race-per-URL shape:
confirmed live, NBC serves every district for a state in one bulk
"house-results" page under districtTables[].races[] instead, with
candidates living directly on each race entry (no `summary` wrapper) --
see extract_house_district_calls.

Season-slug coverage (confirmed live 2026-08-19): "2026-primary-elections"
works for every state/office tested. NBC has NOT yet published a general-
election equivalent as of this date -- every guessed slug
("2026-general-election(s)", "2026-elections", "2026-midterm-elections")
returned a real 404, and no such link appears anywhere in the page's own
navLinks either -- a real, current gap on NBC's own site, not something
this module can work around by guessing a URL. GENERAL_SEASON_SLUG is left
as None until a real one is confirmed live; every general-election lookup
correctly returns no data until then (see race_url), never a guessed URL.
Since ap_style_call_service's own projection only ever applies to GENERAL
elections (see that module's docstring), this means NBC corroboration is
correctly a no-op (never blocking, see corroborates_with_external_votes)
until NBC publishes a real general-election page -- not a bug, a real,
disclosed sequencing gap.

Pure functions only -- no DB dependency (matching every other *_client.py
in this app), but SYNCHRONOUS httpx, not async -- unlike this app's
ResultsProvider-facing clients (alaska_client.py, kansas_client.py, ...),
this one is only ever consumed directly from a synchronous FastAPI route
(routes_map.py, via nbc_call_service.py), never from the async
live_updater.py polling pipeline, matching app/services/fec_service.py's
same sync convention for the same reason. See app/services/
nbc_call_service.py for the DB-touching adapter (candidate name matching,
per-Race orchestration).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from app.models.election import ElectionType, OfficeType

BASE_URL = "https://www.nbcnews.com/firecracker/api/v2/state-results"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}

PRIMARY_SEASON_SLUG = "2026-primary-elections"
# A real, separate NBC "season" namespace for special elections (confirmed
# live 2026-08-25 against South Carolina's own real Senate special runoff:
# "2026-primary-elections/south-carolina-senate-results" resolves to an
# unrelated, apparently-stale South Carolina Senate page, NOT the special
# race, while "2026-primary-special-elections/south-carolina-senate-runoff-
# results" is the real, live, correct one -- isSpecial/isRunoff both true).
# Only confirmed for this one race so far; see special_election_race_url's
# own docstring for the narrow, explicit scope this is used with.
SPECIAL_PRIMARY_SEASON_SLUG = "2026-primary-special-elections"
# Not yet real -- see module docstring. Kept as an explicit None (never a
# guessed string) so a general-election lookup fails closed to "no data"
# rather than silently hitting a URL that doesn't exist.
GENERAL_SEASON_SLUG: str | None = None

# Confirmed live 2026-08-19 against real senate/governor/attorney-general/
# secretary-of-state/house result pages. Other OfficeTypes this app tracks
# (LIEUTENANT_GOVERNOR, BALLOT_MEASURE, OTHER_STATEWIDE, HYPOTHETICAL_MARGIN)
# have no confirmed NBC results page and are deliberately left unmapped --
# is_supported_office correctly reports them as uncovered rather than
# guessing a slug.
_OFFICE_SLUG: dict[OfficeType, str] = {
    OfficeType.SENATE: "senate",
    OfficeType.GOVERNOR: "governor",
    OfficeType.ATTORNEY_GENERAL: "attorney-general",
    OfficeType.SECRETARY_OF_STATE: "secretary-of-state",
    OfficeType.HOUSE: "house",  # bulk per-district page -- see extract_house_district_calls
}


def is_supported_office(office_type: OfficeType) -> bool:
    return office_type in _OFFICE_SLUG


def season_slug(election_type: ElectionType) -> str | None:
    return PRIMARY_SEASON_SLUG if election_type == ElectionType.PRIMARY else GENERAL_SEASON_SLUG


def state_slug(state_name: str) -> str:
    return state_name.lower().replace(" ", "-")


def special_election_race_url(state_name: str, office_type: OfficeType, *, runoff: bool) -> str | None:
    """URL for a real special election's own NBC results page -- narrowly
    confirmed live so far only for South Carolina's real 2026 Senate special
    runoff (results_provider.NbcSouthCarolinaSenateSpecialResultsProvider),
    not a general-purpose special-election URL builder the way race_url is
    for regular primaries. `runoff` picks the "-runoff-results" slug
    (confirmed live) over the bare "-results" slug (the special race's own
    first round -- NOT separately confirmed live, since this app never
    needs live coverage of an already-CALLED historical first round)."""
    office_part = _OFFICE_SLUG.get(office_type)
    if office_part is None:
        return None
    suffix = "runoff-results" if runoff else "results"
    return f"{BASE_URL}/{SPECIAL_PRIMARY_SEASON_SLUG}/{state_slug(state_name)}-{office_part}-{suffix}"


def race_url(state_name: str, office_type: OfficeType, election_type: ElectionType) -> str | None:
    """None when this office type or election season isn't covered (see
    module docstring) -- never a guessed URL."""
    season = season_slug(election_type)
    office_part = _OFFICE_SLUG.get(office_type)
    if season is None or office_part is None:
        return None
    # DC's chief executive is a real Mayor, not a Governor -- this app models
    # that race as OfficeType.GOVERNOR (matching every other state's "top
    # statewide executive" convention), but NBC's own URL/office taxonomy
    # keeps DC on its real "mayor" slug (supportedOfficeCode "M"), never
    # "governor" -- confirmed live 2026-09-23: .../district-of-columbia-
    # governor-results is a real 404, .../district-of-columbia-mayor-results
    # is the real, live page.
    if state_name == "District of Columbia" and office_type == OfficeType.GOVERNOR:
        office_part = "mayor"
    return f"{BASE_URL}/{season}/{state_slug(state_name)}-{office_part}-results"


def fetch_race_json(url: str) -> dict | None:
    """None for a real 404 (this race/office/season isn't published on
    NBC's site) -- never an error, since that's the expected, common case
    for most office/state/season combinations."""
    resp = httpx.get(url, headers=HEADERS, timeout=15.0, follow_redirects=True)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


@dataclass(frozen=True)
class NbcCandidateCall:
    name: str
    first_name: str
    last_name: str
    is_winner: bool  # NBC's own real, live isWinner flag
    call_status: str  # NBC's own raw code (e.g. "P" confirmed for "Projected"); "" when uncalled
    votes: int | None
    party: str | None
    # NBC's own real Cloudinary-hosted headshot (media-cldnry.s-nbcnews.com/
    # .../firecracker/headshots/{year}/...) -- already background-removed
    # and pre-sized (confirmed live 2026-08-27: 512x256 RGBA, transparent),
    # the same real convention this app's own locally-hosted candidate
    # photos already use, so a matched real headshot here needs no rembg
    # processing at all -- just download and save as-is. A candidate NBC
    # has no real photo for still gets a real entry here, pointing at
    # NBC's own generic silhouette (.../candidate_fallback_light.png) --
    # see FALLBACK_HEADSHOT_MARKER, never usable as a "real" photo.
    # Defaulted (unlike every other field here) so existing callers/tests
    # built before this field existed keep constructing NbcCandidateCall
    # without needing to know about it.
    headshot_url: str | None = None


@dataclass(frozen=True)
class NbcRaceCalls:
    race_call_status_code: str
    race_call_status_text: str
    calls: list[NbcCandidateCall]


def candidate_call(c: dict) -> NbcCandidateCall | None:
    name = c.get("name")
    if not name:
        return None
    return NbcCandidateCall(
        name=name,
        first_name=c.get("firstName") or "",
        last_name=c.get("lastName") or "",
        is_winner=bool(c.get("isWinner")),
        call_status=c.get("callStatus") or "",
        votes=c.get("votes"),
        party=c.get("party"),
        headshot_url=c.get("headshotUrl") or None,
    )


def extract_calls(data: dict) -> NbcRaceCalls | None:
    """Real per-candidate call data from a single-race NBC response
    (senate/governor/attorney-general/secretary-of-state -- see module
    docstring; house uses extract_house_district_calls instead)."""
    races = data.get("races") or []
    if not races:
        return None
    summary = races[0].get("summary") or {}
    calls = [c for c in (candidate_call(c) for c in summary.get("candidates") or []) if c is not None]
    if not calls:
        return None
    return NbcRaceCalls(
        race_call_status_code=summary.get("callStatusCode") or "",
        race_call_status_text=summary.get("callStatusText") or "",
        calls=calls,
    )


# NBC's own generic silhouette, served for a real candidate it has no real
# photo of (confirmed live) -- never a real, usable photo, so any headshot
# URL containing this marker is treated the exact same as no photo at all.
FALLBACK_HEADSHOT_MARKER = "candidate_fallback"


def is_real_headshot(headshot_url: str | None) -> bool:
    return bool(headshot_url) and FALLBACK_HEADSHOT_MARKER not in headshot_url


def extract_all_calls(data: dict) -> list[NbcCandidateCall]:
    """Every real candidate call across EVERY party's race on a single-race-
    shaped NBC page (senate/governor/attorney-general/secretary-of-state),
    not just races[0] the way extract_calls deliberately stays scoped to
    (see that function's own docstring/callers) -- confirmed live: NBC
    serves each party's primary for the same office as its own separate
    entry in the same `races` array (e.g. races[0] the real Republican
    primary, races[1] the real Democratic one), all from this one URL.
    Needed for real candidate-photo sourcing, which has to see every real
    candidate on the page regardless of party, unlike the single-party
    vote-corroboration extract_calls was built for."""
    out: list[NbcCandidateCall] = []
    for race in data.get("races") or []:
        summary = race.get("summary") or {}
        out.extend(c for c in (candidate_call(c) for c in summary.get("candidates") or []) if c is not None)
    return out


def extract_all_house_calls(data: dict) -> list[NbcCandidateCall]:
    """Every real candidate call across every real district on NBC's bulk
    per-state house-results page (districtTables[].races[], candidates
    directly on each race entry -- see extract_house_district_calls's own
    docstring for this page's real shape). Needed for real candidate-photo
    sourcing across a whole state's House delegation from one fetch,
    rather than extract_house_district_calls's one-district-at-a-time scope."""
    out: list[NbcCandidateCall] = []
    for table in data.get("districtTables") or []:
        for race in table.get("races") or []:
            out.extend(c for c in (candidate_call(c) for c in race.get("candidates") or []) if c is not None)
    return out


def extract_house_district_calls(data: dict, district_number: str) -> NbcRaceCalls | None:
    """Real per-candidate call data for one specific district out of NBC's
    bulk per-state house-results page (districtTables[].races[], candidates
    directly on each race entry -- confirmed live, a different real shape
    than the single-race pages extract_calls handles). Matched by NBC's own
    real `district` integer against this app's own district_number, with
    leading zeros stripped on both sides since neither source's exact
    zero-padding convention can be assumed to match the other's."""
    wanted = str(district_number).lstrip("0") or "0"
    for table in data.get("districtTables") or []:
        for race in table.get("races") or []:
            nbc_district = str(race.get("district") if race.get("district") is not None else "").lstrip("0") or "0"
            if nbc_district != wanted:
                continue
            calls = [c for c in (candidate_call(c) for c in race.get("candidates") or []) if c is not None]
            if not calls:
                return None
            return NbcRaceCalls(
                race_call_status_code=race.get("callStatus") or "",
                race_call_status_text="",
                calls=calls,
            )
    return None


_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}


def _trailing_name_words(name: str) -> list[str]:
    """name's own real words, with a trailing generational suffix
    (Jr./Sr./II/...) stripped -- factored out of surname_key so a
    multi-word real surname can be matched against the same number of
    trailing words instead of always collapsing to one token (see
    match_candidate's own docstring for the real compound-surname case
    this exists for)."""
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    while words and words[-1].strip(".,").lower() in _SUFFIX_WORDS:
        words.pop()
    return words


def surname_key(name: str) -> str:
    """Best-effort real surname -- same convention as every other
    *_client.py's own surname key (strips a trailing generational suffix
    first)."""
    words = _trailing_name_words(name)
    return words[-1].strip(",").lower() if words else ""


def match_candidate(call: NbcCandidateCall, db_candidates: list) -> object | None:
    """Match one NBC candidate call to a Candidate row already loaded for
    this race (each must expose a `.name` attribute).

    NBC's own name formatting doesn't always match this app's stored
    Candidate.name exactly -- confirmed live: NBC's real 2026 Alaska Senate
    page gives "Daniel Sullivan Jr." for the same real candidate this app's
    own roster stores as "Daniel J. Sullivan" (also a real, separate person
    from "Dan Sullivan" in the very same race). Matched by real surname
    first (using NBC's own clean last_name field, not parsed from the
    combined name string), then disambiguated by NBC's own first_name when
    a surname is shared by more than one real candidate in the race. Never
    guesses across a remaining ambiguity -- returns None (omitted from
    results) rather than risk attributing NBC's call to the wrong person.

    NBC's own last_name field can genuinely be more than one word (confirmed
    live: Washington's 3rd district gives last_name="Gluesenkamp Perez" for
    the real incumbent this app's own roster stores as "Marie Gluesenkamp
    Perez") -- matched against the SAME NUMBER of the candidate's own
    trailing words, not surname_key's single-token reduction, so a real
    compound surname isn't silently reduced to just its final word and
    missed. A single-word last_name (the ordinary case) still matches
    exactly one trailing word, identical to the prior behavior.
    """
    surname_words = (
        [w.lower() for w in call.last_name.strip().split()] if call.last_name
        else ([surname_key(call.name)] if surname_key(call.name) else [])
    )
    if not surname_words:
        return None

    def _matches_surname(c) -> bool:
        cand_words = [w.strip(",").lower() for w in _trailing_name_words(c.name)]
        n = len(surname_words)
        return len(cand_words) >= n and cand_words[-n:] == surname_words

    matches = [c for c in db_candidates if _matches_surname(c)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return None
    first_token = call.first_name.strip().lower() if call.first_name else None
    if first_token:
        narrowed = [c for c in matches if c.name.lower().split()[0] == first_token]
        if len(narrowed) == 1:
            return narrowed[0]
    return None
