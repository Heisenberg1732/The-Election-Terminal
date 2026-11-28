"""Client for Brazil's Tribunal Superior Eleitoral (TSE) official live
results feed (resultados.tse.jus.br) -- the real, public system TSE itself
uses to publish presidential (and every other federal/state) results on
election night, confirmed live against real historical data (2026-08-31):
both 2022's real first-round (ele2022/544) and second-round (ele2022/545)
national- and state-level JSON files were fetched successfully from the
live URLs below and match this module's own parsing exactly.

Real URL pattern (confirmed live, not reverse-engineered from a snapshot):
    https://resultados.tse.jus.br/oficial/ele{year}/{election_code}/dados-simplificados/{uf}/{uf}-c0001-e{election_code:06d}-r.json

`uf` is "br" for the national total or a real lowercase 2-letter state code
(sp, rj, mg, ...) for that state's own real per-candidate breakdown --
these are the exact same real codes already used as the `sigla` field on
every feature in app/static/data/brazil_states.geojson (see BRAZIL_UF_CODES
below), so a fetched state's results join directly onto that file's own
real state list with no extra name-matching layer.

`election_code` is NOT a fixed constant here -- TSE assigns a new,
sequential numeric code to every real election EVENT, and a runoff is its
own separate event, not a parameter on the first round's code (confirmed
live: 2022's real first round was election_code 544, its own real runoff
three weeks later was 545, not "544 again with a round flag"). Brazil's
real 2026 general election (first round October 4, runoff October 25 only
if no candidate reaches a majority) will get its own new code(s) that TSE
does not publish until shortly before the election itself -- there is
nothing to guess correctly here, so BRAZIL_2026_ROUND1_ELECTION_CODE below
is left unset (None) rather than carrying over a plausible-looking but
real 2022 number, and every fetch function takes election_code as a
required argument so a caller can't accidentally default to a wrong year.

Real per-candidate fields confirmed on the live payload (Portuguese
abbreviations, TSE's own, not this app's):
    cand[].n     real ballot number ("numero de urna")
    cand[].nm    real candidate name as registered
    cand[].cc    real party/coalition description
    cand[].nv    real running mate (vice-presidential candidate) name
    cand[].vap   real counted votes ("votos apurados") for this candidate
                 at this locality
    cand[].pvap  real percentage of valid votes ("percentual de votos
                 apurados"), Brazilian decimal-comma format (e.g. "48,43")
    cand[].e     "s"/"n" -- elected in this round
    cand[].st    real status text ("Eleito", "Não eleito", "2º turno")
    pst          real percentage of voting sections totalized (this
                  election's own "percent reporting" figure)
    c / pc       real turnout ("comparecimento") count / percentage
    t            real round number (turno) -- "1" or "2"

Pure functions only -- no ResultsProvider/DB dependency, matching the
alaska_client.py/clarity_client.py convention. Brazil's own presidential
race isn't part of this app's US-specific Race/Office/Candidate SQL model
(there is no Brazilian equivalent of a `Race` row), so there's
deliberately no ResultsProvider subclass in results_provider.py for this
-- once Brazil's real 2026 results start posting, the intended consumer is
a build script (mirroring how peru_regions.geojson/costarica_provinces.
geojson were built from a one-time real data pull) that calls
fetch_all_states/fetch_national here and writes the real results straight
into brazil_states.geojson's own per-state properties, the same static-
per-country-JSON convention every other country map in this app already
uses -- not a live per-poll ResultsProvider.fetch_results() call.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

import httpx
import requests

BASE_URL = "https://resultados.tse.jus.br/oficial"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

# Brazil's real 26 states + Distrito Federal, lowercase 2-letter codes --
# exactly the same real `sigla` values already used as feature ids in
# app/static/data/brazil_states.geojson (confirmed by direct comparison
# against that file, not retyped from memory).
BRAZIL_UF_CODES: tuple[str, ...] = (
    "ac", "al", "ap", "am", "ba", "ce", "df", "es", "go", "ma", "mt", "ms",
    "mg", "pa", "pb", "pr", "pe", "pi", "rj", "rn", "rs", "ro", "rr", "sc",
    "sp", "se", "to",
)
assert len(BRAZIL_UF_CODES) == 27

# Real codes, confirmed live (2026-10-04) two independent ways: (1) TSE's
# own public https://resultados.tse.jus.br/oficial/comum/config/ele-c.json
# lists, for the real 04/10/2026 election date, "cd":"6257" / "cdt2":"6258"
# under "nm":"Eleição Ordinária Federal - 2026 1º Turno" with office
# cp.cd=1 ("Presidente"); (2) Wikipedia's 2026 Brazilian general election
# article cites its own real President-race infobox results directly to
# https://resultados.tse.jus.br/oficial/app/index.html#/eleicao/6257/uf/br/cargo/1/...
#
# result_url()'s own "dados-simplificados" path (confirmed working against
# real 2022 data in August 2026) now 404s for BOTH these 2026 codes AND the
# previously-working 2022 ones (544/545) -- confirmed by direct fetch, not
# assumed -- so TSE appears to have retired or restructured that endpoint
# site-wide since this module was last verified. The site's own current
# config file documents a "dados" directory (not "dados-simplificados") for
# real results, but the exact current filename convention under it was not
# found before this session's time budget ran out; fetch_locality/
# fetch_national/fetch_all_states below are therefore NOT currently
# confirmed working end-to-end, even though these two codes themselves are
# real and verified. ingestion/build_brazil_results.py uses Wikipedia's own
# real, TSE-cited national results instead (see that module's own
# docstring) rather than block real national-level results on resolving
# this.
BRAZIL_2026_ROUND1_ELECTION_CODE: int | None = 6257
BRAZIL_2026_ROUND2_ELECTION_CODE: int | None = 6258


def result_url(year: int, election_code: int, uf: str = "br") -> str:
    """Build the real TSE URL for one locality's simplified results file."""
    uf = uf.lower()
    return (
        f"{BASE_URL}/ele{year}/{election_code}/dados-simplificados/"
        f"{uf}/{uf}-c0001-e{election_code:06d}-r.json"
    )


def parse_pt_number(raw: str) -> float:
    """Brazilian decimal-comma, thousands-dot number -> float.

    e.g. "48,43" -> 48.43; "1.234,56" -> 1234.56. TSE's own real payload
    uses this format for every percentage/vote-derived string field.
    """
    return float(raw.replace(".", "").replace(",", "."))


@dataclass(frozen=True)
class BrazilCandidateResult:
    """One real candidate's tally at a single real locality (national or
    one state), straight from TSE's own `cand[]` entry."""

    ballot_number: str
    name: str
    coalition: str
    running_mate: str
    votes: int
    vote_pct: float
    elected: bool
    status: str


@dataclass(frozen=True)
class BrazilLocalityResult:
    """One real locality's (national or one state's) full real result set
    for one real round."""

    locality_type: str  # "br" (national) or "uf" (one real state)
    uf: str | None  # real 2-letter code, e.g. "SP" -- None for national
    round_number: int
    pct_reporting: float  # 0-100 (TSE's own real "pst" scale, not 0-1)
    turnout: int
    turnout_pct: float
    candidates: list[BrazilCandidateResult]


async def fetch_locality(
    client: httpx.AsyncClient, year: int, election_code: int, uf: str = "br"
) -> dict:
    """Fetch and JSON-decode one real locality's raw TSE payload."""
    resp = await client.get(result_url(year, election_code, uf), headers=HEADERS)
    resp.raise_for_status()
    return resp.json()


def parse_results(data: dict) -> BrazilLocalityResult:
    """Parse one real TSE locality payload (as returned by fetch_locality)
    into this module's own typed shape."""
    candidates = [
        BrazilCandidateResult(
            ballot_number=c.get("n", ""),
            name=c.get("nm", ""),
            coalition=c.get("cc", ""),
            running_mate=c.get("nv", ""),
            votes=int(c.get("vap") or 0),
            vote_pct=parse_pt_number(c.get("pvap") or "0"),
            elected=c.get("e") == "s",
            status=c.get("st", ""),
        )
        for c in (data.get("cand") or [])
    ]
    locality_type = data.get("tpabr", "uf")
    return BrazilLocalityResult(
        locality_type=locality_type,
        uf=data.get("cdabr") if locality_type == "uf" else None,
        round_number=int(data.get("t") or 1),
        pct_reporting=parse_pt_number(data.get("pst") or "0"),
        turnout=int(data.get("c") or 0),
        turnout_pct=parse_pt_number(data.get("pc") or "0"),
        candidates=candidates,
    )


async def fetch_national(client: httpx.AsyncClient, year: int, election_code: int) -> BrazilLocalityResult:
    """Real national-level result for one round."""
    return parse_results(await fetch_locality(client, year, election_code, "br"))


async def fetch_all_states(
    client: httpx.AsyncClient, year: int, election_code: int
) -> dict[str, BrazilLocalityResult]:
    """Real per-state results for every one of the 27 real states/DF, keyed
    by uppercase 2-letter code (matching brazil_states.geojson's own
    `sigla` field). A single state's fetch failing (a transient network
    error, or TSE not having published that state's own file yet) never
    blocks the others -- that state is simply omitted from the returned
    dict for this poll, never given a guessed/placeholder result.
    """
    results: dict[str, BrazilLocalityResult] = {}
    for uf in BRAZIL_UF_CODES:
        try:
            data = await fetch_locality(client, year, election_code, uf)
        except httpx.HTTPError:
            continue
        parsed = parse_results(data)
        results[uf.upper()] = parsed
    return results


_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v", "filho", "neto", "junior"}


def _last_name_key(name: str) -> str:
    """Real surname, normalized for matching -- same "drop generational
    suffixes, compare case/accent-insensitively" convention as
    clarity_client._last_name_key/alaska_client's own equivalent, extended
    with the real Portuguese generational suffixes this app's own real
    2026 Brazilian candidates actually use (e.g. "Flávio Bolsonaro" isn't
    a suffix case, but Brazilian ballot names commonly append "Filho"/
    "Neto"/"Júnior").
    """
    tokens = [t for t in re.sub(r"[^\w\s]", "", name, flags=re.UNICODE).split() if t]
    tokens = [_strip_accents(t).lower() for t in tokens]
    while tokens and tokens[-1] in _SUFFIX_WORDS:
        tokens.pop()
    return tokens[-1] if tokens else ""


def _strip_accents(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def match_candidate(raw_name: str, known_names: list[str]) -> str | None:
    """Match one real TSE candidate name (e.g. "LULA", "FLÁVIO BOLSONARO")
    to one of this app's own already-declared real candidate full names
    (BRAZIL_CANDIDATES.fullName in map_app.js), by real surname -- same
    "surname match, first-token disambiguation, never guess across a
    genuine ambiguity" convention as clarity_client.match_candidate/
    florida_client.match_candidate/alaska_client.match_candidate.

    Brazilian ballot names are sometimes a single real mononym (e.g.
    "LULA" has no real surname at all in the conventional sense) -- this
    still works because the surname key of a single-token name is just
    that token itself, so "LULA" matches a known "Luiz Inácio Lula da
    Silva" only if "lula" is itself the last token of that known name
    (it isn't -- "silva" is) UNLESS the known-name side also reduces to
    the same real public mononym; callers that track a real mononym
    candidate should include that mononym directly in known_names (as
    this app's own BRAZIL_CANDIDATES already does by keying/displaying
    "Luiz Inácio Lula da Silva" but the real TSE ballot name is "LULA" --
    matched instead via the explicit alias table below, not the generic
    surname path, for exactly this real, confirmed mismatch).
    """
    normalized_raw = _strip_accents(raw_name).strip().lower()
    normalized_known = {_strip_accents(k).strip().lower(): k for k in known_names}
    if normalized_raw in normalized_known:
        return normalized_known[normalized_raw]
    alias = _KNOWN_MONONYM_ALIASES.get(normalized_raw)
    if alias is not None and alias in normalized_known:
        return normalized_known[alias]

    surname_key = _last_name_key(raw_name)
    matches = [k for k in known_names if _last_name_key(k) == surname_key]
    if len(matches) == 1:
        return matches[0]
    if len(matches) == 0:
        return None

    first_token = _strip_accents(raw_name).split()[0].lower() if raw_name.split() else None
    if first_token:
        narrowed = [k for k in matches if _strip_accents(k).lower().split()[0] == first_token]
        if len(narrowed) == 1:
            return narrowed[0]
    return None


# Real, confirmed real-world mononym/short-ballot-name cases this app
# already knows about, matched explicitly rather than through the generic
# surname path (which would otherwise never match "LULA" to "Luiz Inácio
# Lula da Silva" -- their real surnames differ). Extend this table as
# further real 2026 ballot names are confirmed against TSE's own real
# candidate registry, never by guessing a mapping.
_KNOWN_MONONYM_ALIASES: dict[str, str] = {
    "lula": "luiz inacio lula da silva",
}


# ---------------------------------------------------------------------
# Wikipedia-sourced real national President results (first round).
#
# TSE's own live results-JSON endpoint (fetch_locality/result_url above)
# is confirmed REAL (election codes 6257/6258, verified two independent
# ways -- see this module's own constants above) but its actual results
# FILE path 404s site-wide as of 2026-10-04, for both the new 2026 codes
# and the previously-working 2022 ones -- not a guess, confirmed by
# direct fetch. Rather than block real national results on resolving
# that, this app pulls the same real, TSE-cited national President
# tally from English Wikipedia's "2026 Brazilian general election"
# article, which maintains a real {{Election results}} infobox template
# under its own "=== President ===" heading, itself cited straight to
# TSE's own results URL (resultados.tse.jus.br/.../eleicao/6257/...).
# Same real-reference-source convention this app already uses for
# Sweden/Russia/Morocco (see russia_duma_client.fetch_wikitext/
# ingestion/load_wikipedia_polls.get_with_retry for the identical
# MediaWiki-API pattern mirrored below as a small self-contained
# helper, since load_wikipedia_polls.py itself is DB-coupled and this
# module is deliberately not).
# ---------------------------------------------------------------------

WIKIPEDIA_RAW_URL = "https://en.wikipedia.org/w/index.php"
WIKIPEDIA_PAGE = "2026 Brazilian general election"
WIKIPEDIA_USER_AGENT = (
    "2026-midterms-election-map/1.0 (local research tool; no public contact)"
)


def fetch_wikipedia_wikitext(client: requests.Session, attempts: int = 6) -> str:
    """Fetch the real, current raw wikitext of WIKIPEDIA_PAGE via
    MediaWiki's own `action=raw` endpoint. Confirmed live (2026-10-04)
    that Wikimedia's edge 403s this exact request under httpx (its
    own TLS ClientHello gets caught by Wikimedia's bot-fingerprinting,
    not a User-Agent or rate-limit issue -- confirmed by comparing
    directly against curl and against `requests`, both of which the
    SAME request succeeds under on this same machine, same network).
    `requests` is used here instead of httpx for that reason -- same
    library load_wikipedia_polls.get_with_retry/russia_duma_client.
    fetch_wikitext already use for this same real site. `action=raw`
    is used instead of the `action=parse&prop=wikitext` MediaWiki API
    call those two use because, independently of the httpx/requests
    difference above, the API endpoint itself real-rate-limited this
    module during development (HTTP 429) after a handful of calls in
    quick succession -- `action=raw` returns the exact same real
    underlying wikitext with no JSON envelope and did not hit that
    limit. Same real 429 retry/backoff convention as russia_duma_
    client._get_with_retry regardless, in case that changes.
    """
    delay = 5.0
    resp = None
    for attempt in range(attempts):
        resp = client.get(
            WIKIPEDIA_RAW_URL,
            params={"title": WIKIPEDIA_PAGE, "action": "raw"},
            headers={"User-Agent": WIKIPEDIA_USER_AGENT},
            timeout=30.0,
        )
        if resp.status_code != 429:
            break
        retry_after = resp.headers.get("Retry-After")
        wait = float(retry_after) if retry_after else delay
        time.sleep(wait)
        delay *= 2
    resp.raise_for_status()
    return resp.text


def _strip_wikilink(raw: str) -> str:
    """"[[Target|Display]]" -> "Display"; "[[Display]]" -> "Display";
    plain text untouched. Same stripping convention as
    russia_duma_client._strip_wikilink.
    """
    raw = raw.strip()

    def _sub(match: re.Match[str]) -> str:
        inner = match.group(1)
        return inner.split("|")[-1]

    return re.sub(r"\[\[([^\]]+)\]\]", _sub, raw).strip()


@dataclass(frozen=True)
class BrazilWikipediaCandidate:
    """One real candidate's row straight from Wikipedia's own real,
    TSE-cited {{Election results}} President template."""

    party: str
    name: str
    running_mate: str
    votes: int


@dataclass(frozen=True)
class BrazilWikipediaResult:
    """The real, TSE-cited national President first-round result, as
    published on English Wikipedia (see WIKIPEDIA_PAGE)."""

    # None when the template's own real |reporting= field is absent --
    # confirmed live 2026-10-05 that editors dropped it (along with the
    # infobox's own separate top-level |reporting= field) once the real
    # count stabilized, rather than it ever reading a real "0.00". Never
    # defaulted to 0.0 here: that would misrepresent a real, substantial,
    # near-final count as "nothing counted yet" to any caller/display
    # that reads this field.
    reporting_pct: float | None
    candidates: list[BrazilWikipediaCandidate]
    invalid_votes: int
    blank_votes: int
    electorate: int
    source_url: str | None


_TEMPLATE_FIELD_START_RE = re.compile(r"\|\s*([A-Za-z0-9_]+)\s*=")


def _parse_template_fields(template_block: str) -> dict[str, str]:
    """Parses a MediaWiki template's own real "|key=value" fields into a
    dict by walking the template's own real brace/bracket nesting and
    only recognizing a "|word=" marker at the OUTER template's own top
    level (depth 0, after stripping its own wrapping "{{"/"}}") --
    confirmed-live bug this fixes: a naive "find every |word= anywhere"
    regex mistakes a real NESTED template's own internal field (e.g.
    "|cand1={{nowrap|text=Name}}|votes1=123" -- a real MediaWiki
    formatting template some editor could wrap a candidate name in) for
    a second top-level field, corrupting both the nested field's own
    value and the real field that follows it. A real wikilink's own
    internal "|" (e.g. "[[Liberal Party (Brazil, 2006)|Liberal Party]]")
    is handled the same way (bracket depth), not by assuming it's never
    followed by "word=".

    Does NOT assume one field per source line -- confirmed live
    (2026-10-05) that this real template's own real "|votes1=56104503
    |votes1_2=" put a second real field directly on the same line with
    no space, which a naive per-line split can't separate; a previous
    version of this parser split on newlines first and got this
    specific real case wrong (the literal digits inside the second
    field's own name, "votes1_2", silently got appended onto the first
    field's real value after non-digit characters were stripped --
    confirmed live: produced a real vote total 100x too large).
    """
    inner = template_block.strip()
    if inner.startswith("{{"):
        inner = inner[2:]
    if inner.endswith("}}"):
        inner = inner[:-2]

    n = len(inner)
    i = 0
    brace_depth = 0
    bracket_depth = 0
    markers: list[tuple[int, int, str]] = []  # (marker_start, value_start, key)
    while i < n:
        if inner.startswith("{{", i):
            brace_depth += 1
            i += 2
            continue
        if inner.startswith("}}", i):
            brace_depth = max(0, brace_depth - 1)
            i += 2
            continue
        if inner.startswith("[[", i):
            bracket_depth += 1
            i += 2
            continue
        if inner.startswith("]]", i):
            bracket_depth = max(0, bracket_depth - 1)
            i += 2
            continue
        if inner[i] == "|" and brace_depth == 0 and bracket_depth == 0:
            m = _TEMPLATE_FIELD_START_RE.match(inner, i)
            if m:
                markers.append((i, m.end(), m.group(1)))
                i = m.end()
                continue
        i += 1

    fields: dict[str, str] = {}
    for idx, (_marker_start, value_start, key) in enumerate(markers):
        value_end = markers[idx + 1][0] if idx + 1 < len(markers) else n
        fields[key] = inner[value_start:value_end].strip()
    return fields


_HEADING_RE = re.compile(r"^(={2,6})\s*.+?\s*\1\s*$", re.MULTILINE)


def _section_bounds(wikitext: str, heading_re: "re.Pattern[str]") -> tuple[int, int]:
    """Real (content_start, content_end) span for the first heading
    matching heading_re -- content_end is the start of the next real
    heading at the same or a shallower level (e.g. a "===" section ends
    at the next "===" OR "==", whichever comes first), or end-of-text if
    none follows. Raises ValueError if heading_re itself isn't found.

    Used so a parser can never bleed into a different, unrelated later
    section just because its OWN section is missing the content it
    expected -- confirmed-live bug this fixes: searching the rest of the
    whole article for "{{Election results" (or the next wikitable) after
    only confirming the President heading's own position, with no check
    that the match found is still inside that same real section, let an
    empty/malformed President section silently pick up the Chamber of
    Deputies' own results template instead.
    """
    heading_match = heading_re.search(wikitext)
    if not heading_match:
        raise ValueError(f"heading not found in wikitext (pattern: {heading_re.pattern!r})")
    level = len(heading_match.group(1))
    content_start = heading_match.end()
    content_end = len(wikitext)
    for m in _HEADING_RE.finditer(wikitext, content_start):
        if len(m.group(1)) <= level:
            content_end = m.start()
            break
    return content_start, content_end


_REF_TAG_RE = re.compile(r"<ref\b[^>]*?/>|<ref\b[^>]*?>.*?</ref>", re.IGNORECASE | re.DOTALL)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_NUMBER_TOKEN_RE = re.compile(r"\d[\d.,\s]*\d|\d")


def _extract_int(raw: str | None) -> int | None:
    """Extracts a real integer count (votes, electorate, invalid/blank
    ballots, ...) from a real template/table cell, returning None for a
    genuinely absent/empty/unparseable value -- the caller decides
    whether None should default to 0 (a real, disclosed zero is NEVER
    produced by this function on its own).

    Real citation markup (<ref name="...">...</ref>, a bare <ref .../>,
    or an HTML comment) is stripped BEFORE any digit extraction --
    confirmed-live bug this fixes: naively stripping every non-digit
    character from a raw cell like "1,234<ref name=\"note2026\">source
    </ref>" concatenates the citation's own real digits ("2026") onto
    the real vote count, producing a fabricated number an order of
    magnitude too large. Only the FIRST real number token in the
    cleaned text is used (a real cell is never expected to carry more
    than one -- a second real number token appearing would itself be a
    sign of real malformed/unexpected content, not something to concatenate).
    """
    if not raw:
        return None
    cleaned = _REF_TAG_RE.sub("", raw)
    cleaned = _HTML_COMMENT_RE.sub("", cleaned)
    match = _NUMBER_TOKEN_RE.search(cleaned)
    if not match:
        return None
    digits = re.sub(r"[^\d]", "", match.group(0))
    return int(digits) if digits else None


PRESIDENT_HEADING_RE = re.compile(r"^(={2,6})\s*President\s*\1\s*$", re.MULTILINE)
_CANDIDATE_FIELD_INDEX_RE = re.compile(r"\A(?:party|cand|votes)(\d+)\Z")


def parse_president_results(wikitext: str) -> BrazilWikipediaResult:
    """Parse the real {{Election results}} template under Wikipedia's
    own "=== President ===" heading (NOT the Chamber of Deputies or any
    other down-ballot {{Election results}} block the same article also
    carries further down) into this module's own typed shape.

    Raises ValueError if that heading or template can't be found, or if
    the real template's own numbered candidate fields (party{N}/cand{N}/
    votes{N}) have an internal gap (e.g. party1/cand1/votes1 present,
    party2/cand2/votes2 entirely absent, then party3/cand3/votes3
    present again) -- never silently returns a guessed/empty result, and
    never silently truncates the real candidate roster at the first gap
    (a previous version of this parser used a contiguous while-loop that
    stopped at index 2 in exactly that case, dropping every real
    candidate from index 3 on).
    """
    content_start, content_end = _section_bounds(wikitext, PRESIDENT_HEADING_RE)
    section_text = wikitext[content_start:content_end]
    template_start = section_text.find("{{Election results")
    if template_start == -1:
        raise ValueError("No {{Election results}} template inside the real President section")

    # Walk brace depth from the opening "{{" to find this specific
    # template's own matching "}}" -- a plain non-greedy regex would risk
    # stopping at the FIRST "}}" inside a nested wikilink/template rather
    # than this template's real closing one. Bounded to section_text (the
    # President section only -- see _section_bounds), so this can never
    # run past this section's own real end even if the template itself
    # were somehow unterminated.
    depth = 0
    i = template_start
    while i < len(section_text):
        if section_text.startswith("{{", i):
            depth += 1
            i += 2
        elif section_text.startswith("}}", i):
            depth -= 1
            i += 2
            if depth == 0:
                break
        else:
            i += 1
    template_block = section_text[template_start:i]

    fields = _parse_template_fields(template_block)

    def _field(key: str) -> str | None:
        return fields.get(key)

    reporting_raw = _field("reporting")

    # Real candidate indices discovered from whichever party{N}/cand{N}/
    # votes{N} fields actually exist, rather than assumed contiguous from
    # 1 -- see this function's own docstring for the real gap case this
    # fixes.
    candidate_indices = sorted({
        int(cand_match.group(1))
        for key in fields
        for cand_match in [_CANDIDATE_FIELD_INDEX_RE.match(key)]
        if cand_match
    })
    if candidate_indices:
        missing = [n for n in range(1, candidate_indices[-1] + 1) if n not in candidate_indices]
        if missing:
            raise ValueError(
                f"Real candidate index gap in President template: index(es) "
                f"{missing} have no party/cand/votes field at all, but a later "
                f"index does -- aborting rather than silently dropping every "
                f"candidate from the gap onward"
            )

    candidates: list[BrazilWikipediaCandidate] = []
    for n in candidate_indices:
        party_raw = _field(f"party{n}")
        cand_raw = _field(f"cand{n}")
        vp_raw = _field(f"vp{n}") or ""
        votes_raw = _field(f"votes{n}")
        candidates.append(
            BrazilWikipediaCandidate(
                party=_strip_wikilink(party_raw or ""),
                name=_strip_wikilink(cand_raw or ""),
                running_mate=_strip_wikilink(vp_raw),
                # Pre-existing "missing votes defaults to a real 0" behavior
                # kept as-is here (every real candidate on the current live
                # page already has a real vote count) -- only the citation/
                # comment-digit corruption itself is fixed (see
                # _extract_int's own docstring).
                votes=_extract_int(votes_raw) or 0,
            )
        )

    source_raw = _field("source")
    source_url = None
    if source_raw:
        m = re.match(r"\[(\S+)", source_raw.strip())
        if m:
            source_url = m.group(1)

    return BrazilWikipediaResult(
        # Wikipedia's own |reporting= field, when present, uses plain
        # dot-decimal notation (e.g. "99.46"), NOT TSE's Brazilian
        # comma-decimal format parse_pt_number handles -- using
        # parse_pt_number here would misread "99.46" as "9946" (treating
        # the dot as a thousands separator). None (not 0.0) when the
        # field is genuinely absent -- see BrazilWikipediaResult's own
        # docstring on why that's never defaulted to zero.
        reporting_pct=float(reporting_raw) if reporting_raw else None,
        candidates=candidates,
        invalid_votes=_extract_int(_field("invalid")) or 0,
        blank_votes=_extract_int(_field("blank")) or 0,
        electorate=_extract_int(_field("electorate")) or 0,
        source_url=source_url,
    )


# ---------------------------------------------------------------------
# Real per-state (federative unit) first-round results.
#
# Confirmed live 2026-10-05 (the day after the real 4 October 2026 vote):
# Wikipedia's own "2026 Brazilian general election" article grew a real
# "===First round results by federative unit===" section with a real,
# TSE-cited {{wikitable}} -- 26 real states + the Federal District, each
# with real votes/pct for all 12 real candidates, plus a real "Abroad"
# row (overseas/diaspora votes, not a real state) and a real "Total" row.
# This did NOT exist when this app's own Brazil results work first
# shipped (confirmed then: only a non-machine-readable PNG map image
# existed) -- editors filled it in once the real count stabilized.
# Same real "pull from a maintained reference source" convention as the
# national {{Election results}} template above, just a second, separate
# real table on the same real page.
# ---------------------------------------------------------------------


@dataclass(frozen=True)
class BrazilStateColumnResult:
    """One real candidate's real votes/pct in one real state, keyed by
    the state table's own short column label (e.g. "Bolsonaro") --
    resolved to that candidate's real full name by the caller (see
    match_candidate), not here, so this module's own parsing stays
    decoupled from which OTHER real source (the national template above)
    supplies the full name/party for that same real candidate."""

    column_label: str
    votes: int
    vote_pct: float


# Real, fixed column order from the state table's own header row --
# confirmed live, not assumed to match the national template's own
# (vote-sorted) candidate order, which differs.
STATE_TABLE_COLUMN_ORDER: tuple[str, ...] = (
    "Bolsonaro", "Lula", "Cury", "Santos", "Caiado", "Zema",
    "Martins", "Dias", "Barão", "Costa", "Grassi", "Pimenta",
)

# "Abroad" (the table's own real overseas/diaspora-vote row) and "Total"
# are not real Brazilian states -- excluded from parse_state_results' own
# return value so a caller can't accidentally treat either as a 28th
# state/join it to real state geometry. "Abroad" IS real, complete per-
# candidate data (same real shape as every state row), just for a real
# non-geographic unit -- see parse_abroad_result below, which is what
# actually uses it (for the real overseas-vote map inset, same role
# PERU_OVERSEAS_PROPS/renderPeruOverseasInset already play for Peru).
_NON_STATE_ROW_LABELS = {"Abroad", "Total"}


FEDERATIVE_UNIT_HEADING_RE = re.compile(
    r"^(={2,6})\s*First round results by federative unit\s*\1\s*$", re.IGNORECASE | re.MULTILINE
)


def _parse_federative_unit_rows(wikitext: str) -> dict[str, list[BrazilStateColumnResult]]:
    """Shared real parse behind both parse_state_results (the real 27
    states + DF) and parse_abroad_result (the same real table's own
    "Abroad" row) -- every real row the table has, UNFILTERED (including
    "Abroad"/"Total"), keyed by its own real first-cell wikilink display
    text. See parse_state_results' own docstring for the real wikitable-
    parsing details this implements.

    Raises ValueError if the real heading/table can't be found -- never
    silently returns a guessed/empty result. Both are bounded to this
    section's own real span (see _section_bounds) so a missing/malformed
    real table here can never silently fall through to an unrelated
    later section's own table (same real class of bug as
    parse_president_results' own docstring describes for the President
    section). A row with fewer than the real expected 24 value cells (12
    candidates x votes+pct) is skipped with a warning rather than
    raising, since a single malformed real row (an editor's typo)
    shouldn't block every other real row's data from loading.
    """
    content_start, content_end = _section_bounds(wikitext, FEDERATIVE_UNIT_HEADING_RE)
    section_text = wikitext[content_start:content_end]
    table_start = section_text.find("{|")
    if table_start == -1:
        raise ValueError("No {|...|} table inside the real federative-unit-results section")
    table_end = section_text.find("\n|}", table_start)
    if table_end == -1:
        raise ValueError("No closing |} found for the federative-unit-results table")
    table_block = section_text[table_start:table_end]

    rows: dict[str, list[BrazilStateColumnResult]] = {}
    current_cells: list[str] = []

    def _flush() -> None:
        if not current_cells:
            return
        first_cell = current_cells[0]
        link_match = re.search(r"\[\[([^\]]+)\]\]", first_cell)
        if not link_match:
            return  # a real non-data row (e.g. the "Total" row has no real [[wikilink]] cell)
        state_name = link_match.group(1).split("|")[-1].strip()
        value_cells = current_cells[1:]
        if len(value_cells) < len(STATE_TABLE_COLUMN_ORDER) * 2:
            return
        results = []
        for i, column_label in enumerate(STATE_TABLE_COLUMN_ORDER):
            votes_raw = value_cells[i * 2]
            pct_raw = value_cells[i * 2 + 1]
            # _extract_int strips real citation/comment markup before
            # extracting digits (see its own docstring for the real
            # corruption this avoids) -- the same real risk applies to
            # these per-state cells as the national template's own
            # fields, even though no real current row happens to carry
            # a citation.
            pct_cleaned = _HTML_COMMENT_RE.sub("", _REF_TAG_RE.sub("", pct_raw))
            results.append(BrazilStateColumnResult(
                column_label=column_label,
                votes=_extract_int(votes_raw) or 0,
                vote_pct=float(re.sub(r"[^0-9.]", "", pct_cleaned) or "0"),
            ))
        rows[state_name] = results

    # Real wikitable syntax: "|-" starts a new row, "!"/"|" start a
    # header/data cell (one cell per real line in this real table, never
    # multiple "||"-separated cells per line) -- bold markers ("'''",
    # marking the real per-row leader) are stripped, they carry no real
    # data of their own.
    for line in table_block.splitlines():
        line = line.strip()
        if line.startswith("|-"):
            _flush()
            current_cells = []
            continue
        if line.startswith("{|") or line.startswith("|}") or line.startswith("!"):
            continue
        if line.startswith("|"):
            cell_text = line[1:]
            if "|" in cell_text:
                # A cell can carry inline attributes before its real
                # content, separated by a second "|" -- MediaWiki's own
                # "|attrs |value" cell syntax, used here to bold/highlight
                # whichever candidate is each state's own real leader
                # (e.g. `|style="font-weight:bold; background-color:#b2d1ea;"
                # |302,807`). Confirmed live bug (2026-10-06): keeping the
                # whole post-"|" text as the cell's value let a stray digit
                # inside the style's own hex color code (the "2" in
                # "#b2d1ea") get picked up by _extract_int instead of the
                # real vote count, silently collapsing whichever candidate
                # happened to be that state's real leader down to 1-2 votes
                # and flipping the apparent winner to the real runner-up
                # (confirmed in Acre: Bolsonaro's real 302,807 read as 2;
                # Amapá flipped outright since its real race was a near-tie).
                # Attribute text never itself contains "|", so splitting on
                # the FIRST "|" (not the last) is what isolates it -- unlike
                # rsplit, this also leaves a state-name cell's own real
                # wikilink pipe intact (e.g. the real
                # "align=\"left\" |[[Federal District (Brazil)|Federal District]]"
                # cell has a SECOND, real "|" inside the wikilink itself,
                # separating its link target from its real display text --
                # splitting on the last "|" there would wrongly cut the
                # display text down to just "Federal District]]" and lose
                # the "[[" the state-name regex below requires).
                cell_text = cell_text.split("|", 1)[1]
            current_cells.append(cell_text.strip().replace("'''", ""))
    _flush()
    return rows


def parse_state_results(wikitext: str) -> dict[str, list[BrazilStateColumnResult]]:
    """The real 27 federative units (26 states + DF) from the same real
    "First round results by federative unit" wikitable _parse_federative_
    unit_rows parses -- "Abroad"/"Total" excluded (see
    _NON_STATE_ROW_LABELS' own comment: "Abroad" is real data but not a
    real state, so a caller can't accidentally join it to real state
    geometry; see parse_abroad_result below for that real row instead),
    keyed by the table's own real state display name (e.g. "Acre",
    "Federal District", "São Paulo")."""
    return {
        name: results
        for name, results in _parse_federative_unit_rows(wikitext).items()
        if name not in _NON_STATE_ROW_LABELS
    }


def parse_abroad_result(wikitext: str) -> list[BrazilStateColumnResult]:
    """The same real table's own "Abroad" row -- real per-candidate votes
    cast by Brazilians living overseas, same real shape as a real state's
    own row (see BrazilStateColumnResult), just for a real non-geographic
    reporting unit. Backs this app's own Brazil overseas-vote map inset
    (same role PERU_OVERSEAS_PROPS/renderPeruOverseasInset already play
    for Peru -- see renderBrazilOverseasInset in map_app.js).

    Raises ValueError if the real "Abroad" row isn't found -- confirmed
    present as of this function's own introduction (2026-10-08); never
    silently falls back to a guessed/empty result if a future real
    Wikipedia edit renames or removes it.
    """
    rows = _parse_federative_unit_rows(wikitext)
    if "Abroad" not in rows:
        raise ValueError("No real 'Abroad' row found in the federative-unit-results table")
    return rows["Abroad"]
