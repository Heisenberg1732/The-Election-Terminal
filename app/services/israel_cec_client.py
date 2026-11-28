"""Israel CEC record types, strict validation and compatible CKAN entry points.

Current transport/fallback implementation: israel_cec_sources.py. The historical
source notes below describe discovery in September, not verified current live
availability. On 2026-10-27 a read-only check found catalogue resources through
Knesset 25 only. Do not treat the open-data archive as a verified live feed.

Real source chain, confirmed live, not assumed:
  - The CEC's own real live results site, votes{N}.bechirot.gov.il
    (confirmed live for N=25: votes25.bechirot.gov.il/ballotresults),
    posts real live vote counts as they come in on election night. That
    page itself has no real documented JSON API (developers who've
    scraped it before had to use browser automation -- confirmed live
    via public repos), but the CEC ALSO republishes the SAME real
    underlying data as a clean, queryable dataset on data.gov.il (CKAN),
    which this module reads instead -- structured, no headless browser
    needed, matching this app's own established "prefer a real
    structured API over scraping rendered HTML" convention everywhere
    else (see e.g. russia_duma_client.py's own Wikipedia-table
    preference).
  - Real per-locality results: data.gov.il's own "votes-knesset" CKAN
    package (organization: central-election-committee), one real
    resource per past Knesset, named "תוצאות האמת של הבחירות לכנסת
    ה-{N} לפי יישובים" ("True results of the Knesset {N} elections by
    locality") -- confirmed live for Knessets 16 through 25. No real
    Knesset 26 resource exists yet as of 2026-09-23 (expected -- voting
    is 2026-10-27); RESOURCE DISCOVERY here is dynamic (search this
    package's own real resource list for the real Knesset-26 name),
    never a hardcoded/guessed resource id, so this module picks the
    real resource up automatically the moment the CEC actually
    publishes it, same "never a guessed URL" convention as russia_duma_
    client.py's own module docstring.
  - Real ballot-letter -> party-name crosswalk: data.gov.il's own
    separate "candidates-lists" CKAN package (same real
    central-election-committee organization), one real resource per
    Knesset, named "רשימות המועמדים לכנסת ה-{N}" ("List of candidates
    for the Knesset {N}") -- one real row per CANDIDATE, but every row
    of the same real list carries that list's own real "אותיות"
    (letters) and "שם הרשימה" (list name) identically, so the real
    letter<->name crosswalk is just the real distinct (letters, name)
    pairs. Confirmed live for Knessets 19 through 24 -- lags even
    "votes-knesset" (no real Knesset 25 resource exists there yet
    either, confirmed live), so this module's own real Knesset-26
    lookup here is discovered independently and may genuinely become
    available on a different real date than the locality results do.

Real, deliberate scope limit: this module reports real LIVE NATIONAL
vote counts/percentages and real national turnout as counting
progresses -- it does NOT compute Israel's own real Bader-Ofer seat-
apportionment formula (materially more complex than simple
proportionality, with its own real inter-party vote-sharing agreements
factored in) -- official real SEATS still come from ingestion/build_
israel_election_results.py's own existing Wikipedia {{Election
results}} parse once the CEC's own real official count is certified and
Wikipedia's editors post it. This module's own real value is being
LIVE (near real-time as this app's own recurring updater polls it)
where Wikipedia is editor-dependent and typically lags real vote
counting by hours.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import httpx

CKAN_BASE = "https://data.gov.il/api/3/action"
MAX_PAGES = 20
VOTES_PACKAGE_ID = "votes-knesset"
CANDIDATES_PACKAGE_ID = "candidates-lists"

# Real, standard Israeli CEC column names, confirmed live against the
# real Knesset 25 per-locality resource -- these 8 never vary between
# Knessets (only the per-party letter columns after them do, since the
# real running parties/letters differ every real cycle).
COL_LOCALITY_NAME = "שם ישוב"
COL_LOCALITY_CODE = "סמל ישוב"
COL_ELIGIBLE_VOTERS = "בזב"  # בעלי זכות בחירה
COL_VOTES_CAST = "מצביעים"
COL_DISQUALIFIED = "פסולים"
COL_VALID_VOTES = "כשרים"
_NON_PARTY_COLUMNS = {
    "_id", "סמל ועדה", COL_LOCALITY_NAME, COL_LOCALITY_CODE,
    COL_ELIGIBLE_VOTERS, COL_VOTES_CAST, COL_DISQUALIFIED, COL_VALID_VOTES,
}


async def _ckan_get(http_client: httpx.AsyncClient, action: str, **params) -> dict:
    resp = await http_client.get(f"{CKAN_BASE}/{action}", params=params, timeout=60.0)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("success"):
        raise RuntimeError(f"CKAN action {action} failed: {data}")
    return data["result"]


async def find_resource_id(http_client: httpx.AsyncClient, package_id: str, knesset_number: int, name_contains: str) -> str | None:
    """Real, dynamic resource discovery -- searches package_id's own
    real resource list for one whose real name contains BOTH the real
    Hebrew "ה-{N}" Knesset-number marker and name_contains (e.g. "לפי
    יישובים", to pick the real per-locality resource over the real
    per-ballot-box one in the same package). Returns None (never a
    guessed id) when no real match exists yet."""
    result = await _ckan_get(http_client, "package_show", id=package_id)
    marker = f"ה-{knesset_number}"
    for resource in result.get("resources", []):
        name = resource.get("name", "")
        if marker in name and name_contains in name and resource.get("datastore_active"):
            return resource["id"]
    return None


async def _fetch_all_datastore_records(http_client: httpx.AsyncClient, resource_id: str) -> list[dict]:
    """Real datastore_search, paged (CKAN's own default page cap is
    typically far below a real ~1,300-locality or real multi-thousand-
    candidate result set) -- keeps fetching until a real page comes back
    shorter than requested."""
    records: list[dict] = []
    offset = 0
    limit = 1000
    for _ in range(MAX_PAGES):                                           # bounded: a feed that never returns a short page cannot loop forever
        result = await _ckan_get(http_client, "datastore_search", resource_id=resource_id, limit=limit, offset=offset)
        page = result.get("records", [])
        records.extend(page)
        total = result.get("total")
        if len(page) < limit or (isinstance(total, int) and len(records) >= total):
            if isinstance(total, int) and len(records) != total:
                raise CecSchemaError(f"datastore reported {total} records but {len(records)} were read")
            return records
        offset += limit
    raise CecSchemaError(f"more than {MAX_PAGES * limit} records; refusing to guess at the rest")


@dataclass(frozen=True)
class LocalityResult:
    name: str
    code: int
    eligible_voters: int
    votes_cast: int
    disqualified: int
    valid_votes: int
    votes_by_letters: dict[str, int] = field(default_factory=dict)


class CecSchemaError(ValueError):
    """The CEC payload is not what the parser was written for. Raised instead of coercing to zero, so a malformed feed keeps the last good result rather than publishing wrong counts."""


def _parse_int(value, field_name: str = "value", *, blank_is_zero: bool = False) -> int:
    """Strict integer: digits only (an integral float or a thousands-separated string is tolerated). A blank cell is zero only where the caller says a blank means no votes (a list's own
    column); everywhere else a missing/garbled number is a schema error, never a silent 0."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if blank_is_zero:
            return 0
        raise CecSchemaError(f"{field_name}: missing")
    try:
        if isinstance(value, float):
            if value != int(value):
                raise ValueError
            return int(value)
        if isinstance(value, bool):
            raise ValueError
        return int(str(value).strip().replace(",", ""))
    except (TypeError, ValueError, OverflowError):
        raise CecSchemaError(f"{field_name}: {value!r} is not an integer") from None


def _parse_locality_records(records: list[dict]) -> list[LocalityResult]:
    out: list[LocalityResult] = []
    for rec in records:
        for required in (COL_LOCALITY_NAME, COL_LOCALITY_CODE, COL_ELIGIBLE_VOTERS, COL_VOTES_CAST, COL_DISQUALIFIED, COL_VALID_VOTES):
            if required not in rec:
                raise CecSchemaError(f"locality record lacks the column {required!r}")
        votes_by_letters = {}
        for k, v in rec.items():
            if k in _NON_PARTY_COLUMNS:
                continue
            n = _parse_int(v, f"{rec.get(COL_LOCALITY_NAME)}/{k}", blank_is_zero=True)
            if n < 0:
                raise CecSchemaError(f"{k}: negative votes")
            if n:
                votes_by_letters[k] = n
        loc = LocalityResult(
            name=str(rec[COL_LOCALITY_NAME]).strip(),
            code=_parse_int(rec[COL_LOCALITY_CODE], COL_LOCALITY_CODE),
            eligible_voters=_parse_int(rec[COL_ELIGIBLE_VOTERS], COL_ELIGIBLE_VOTERS),
            votes_cast=_parse_int(rec[COL_VOTES_CAST], COL_VOTES_CAST),
            disqualified=_parse_int(rec[COL_DISQUALIFIED], COL_DISQUALIFIED),
            valid_votes=_parse_int(rec[COL_VALID_VOTES], COL_VALID_VOTES),
            votes_by_letters=votes_by_letters,
        )
        if not loc.name or any(n < 0 for n in (loc.code, loc.eligible_voters, loc.votes_cast, loc.disqualified, loc.valid_votes)):
            raise CecSchemaError("locality identity and counts must be present and non-negative")
        if sum(votes_by_letters.values()) != loc.valid_votes:
            raise CecSchemaError(f"{loc.name}: list votes do not add up to valid votes")
        # A pseudo-locality with no registered voters of its own (the CEC's external / double-envelope ballots: soldiers, diplomats, prisoners, voters outside their own station) carries ballots
        # but 0 eligible voters, as it does in the real Knesset 25 file; only a real locality is held to "ballots cast <= eligible voters".
        over_cast = loc.eligible_voters > 0 and loc.votes_cast > loc.eligible_voters
        if loc.valid_votes + loc.disqualified > loc.votes_cast or over_cast:
            raise CecSchemaError(f"{loc.name}: valid + invalid exceeds ballots cast, or ballots cast exceed eligible voters")
        out.append(loc)
    codes = [loc.code for loc in out]
    if len(codes) != len(set(codes)):
        raise CecSchemaError("duplicate locality codes")                 # a repeated or overlapping page would double-count
    return out


async def fetch_locality_results(knesset_number: int) -> list[LocalityResult] | None:
    """Real per-locality results for knesset_number, or None when the
    CEC hasn't published that real Knesset's own resource on data.gov.il
    yet (never fabricated/estimated in the meantime)."""
    async with httpx.AsyncClient(follow_redirects=True) as http_client:
        resource_id = await find_resource_id(http_client, VOTES_PACKAGE_ID, knesset_number, "לפי יישובים")
        if resource_id is None:
            return None
        records = await _fetch_all_datastore_records(http_client, resource_id)
    return _parse_locality_records(records)


async def fetch_party_letters(knesset_number: int) -> dict[str, str] | None:
    """Real {letters: list_name} crosswalk for knesset_number, built
    from the real distinct (אותיות, שם הרשימה) pairs in the CEC's own
    real candidates-lists resource for that Knesset -- or None when
    that real resource doesn't exist on data.gov.il yet."""
    async with httpx.AsyncClient(follow_redirects=True) as http_client:
        resource_id = await find_resource_id(http_client, CANDIDATES_PACKAGE_ID, knesset_number, "")
        if resource_id is None:
            # This package's own real resource names have no real "לפי
            # X" qualifier (unlike votes-knesset's locality/ballot-box
            # split) -- an empty name_contains matches on the real "ה-N"
            # marker alone, which is already unambiguous here.
            return None
        records = await _fetch_all_datastore_records(http_client, resource_id)
    crosswalk: dict[str, str] = {}
    for rec in records:
        letters = (rec.get("אותיות") or "").strip()
        name = (rec.get("שם הרשימה") or "").strip()
        if letters and name and letters not in crosswalk:
            crosswalk[letters] = name
    return crosswalk or None


@dataclass(frozen=True)
class LiveNationalSummary:
    knesset_number: int
    eligible_voters: int | None
    votes_cast: int | None
    disqualified: int | None
    valid_votes: int
    localities_reporting: int | None
    votes_by_letters: dict[str, int]
    votes_by_party_name: dict[str, int]  # only letters resolved by fetch_party_letters
    unresolved_votes: int = 0            # votes for letters with no known list name: kept in votes_by_letters and counted here, never dropped from the totals
    localities: tuple = ()               # the per-locality rows (LocalityResult), for placing votes in districts by geography
    party_letters: tuple = ()            # (letters, list name) pairs: the crosswalk the national names came from
    source_info: dict = field(default_factory=dict, compare=False)


def summarize_national(localities: list[LocalityResult], party_letters: dict[str, str] | None, knesset_number: int) -> LiveNationalSummary:
    votes_by_letters: dict[str, int] = {}
    for loc in localities:
        for letters, votes in loc.votes_by_letters.items():
            votes_by_letters[letters] = votes_by_letters.get(letters, 0) + votes
    votes_by_party_name: dict[str, int] = {}
    if party_letters:
        for letters, votes in votes_by_letters.items():
            name = party_letters.get(letters)
            if name:
                votes_by_party_name[name] = votes_by_party_name.get(name, 0) + votes
    resolved = sum(votes_by_party_name.values())
    return LiveNationalSummary(
        unresolved_votes=sum(votes_by_letters.values()) - resolved,
        knesset_number=knesset_number,
        eligible_voters=sum(loc.eligible_voters for loc in localities),
        votes_cast=sum(loc.votes_cast for loc in localities),
        disqualified=sum(loc.disqualified for loc in localities),
        valid_votes=sum(loc.valid_votes for loc in localities),
        localities_reporting=sum(loc.votes_cast > 0 for loc in localities),
        votes_by_letters=votes_by_letters,
        votes_by_party_name=votes_by_party_name,
        localities=tuple(localities),
        party_letters=tuple((party_letters or {}).items()),
    )


async def fetch_live_national_summary(knesset_number: int = 26) -> LiveNationalSummary | None:
    """Current-election CKAN returns, using datastore or official file exports.

    Availability and publication cadence must be verified independently; the
    historical catalogue does not establish election-night live coverage.
    """
    from app.services.israel_cec_sources import fetch_ckan_summary

    return await fetch_ckan_summary(knesset_number)
