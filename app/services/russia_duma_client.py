"""Client for the 2026 Russian State Duma (legislative) election.

Sourced from Russian Wikipedia's own single, actively-maintained results
page -- confirmed live 2026-09-14:
  https://ru.wikipedia.org/wiki/Выборы_в_Государственную_думу_(2026):_результаты_по_одномандатным_округам
("2026 State Duma election: results by single-mandate constituency").
Unlike the UK's Democracy Club, Russia has no public structured elections
API and the CEC's own site (cikrf.ru) is unreachable from this app's own
network (confirmed directly: connection refused) -- this Wikipedia page is
the real, actively-maintained (last edited 2026-09-13, one day before this
module was built) alternative, the same "Wikipedia's own structured
results table" fallback this app's Germany scraper already uses.

This ONE page covers this app's real needs across the whole election
lifecycle, the same way the UK's Democracy Club ballot endpoint does:
  - Right now (pre-election): a real national candidacy-by-party summary
    table, plus, for each of the 225 real single-mandate constituencies,
    its own real registered-candidate roster (party + name + status) with
    empty Votes/% columns.
  - After polls close (voting itself runs 2026-09-18 through 09-20): the
    same page's Votes/% columns and per-constituency turnout/invalid-
    ballot rows get filled in as results are declared, re-scraped by
    ingestion/build_russia_duma_results.py's own recurring updater.

Real, sourced complication this module handles explicitly: 6 of the 225
constituencies sit in Crimea, Sevastopol, and the four Ukrainian oblasts
Russia annexed in 2022 (Donetsk, Luhansk, Zaporizhzhia, Kherson) --
marked with a trailing "*" in the source itself (see DISPUTED_TERRITORY_
REGIONS). This app's own regions boundary file uses internationally-
recognized borders and has no polygon for any of them, so they're
deliberately excluded from any region-boundary matching this module does
-- their real candidate data still flows through UNCHANGED (see
parse_constituencies), just carrying is_disputed_territory=True so a
caller can list them without drawing them on the region map.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import requests

from ingestion.load_wikipedia_polls import _heading_outline, clean_cell

API = "https://ru.wikipedia.org/w/api.php"
PAGE_TITLE = "Выборы в Государственную думу (2026): результаты по одномандатным округам"
# The Duma is a MIXED system -- 225 single-mandate seats (PAGE_TITLE above)
# PLUS 225 separate party-list ("federal district") seats, voters casting
# one ballot of each kind. This second page is the main election article,
# which carries the federal-district vote-share table under its own real
# "== Результаты == / === Федеральный округ ===" heading (confirmed live
# 2026-09-25) -- there is no dedicated "результаты по партийным спискам"
# sub-page for 2026 yet the way there was for 2021.
MAIN_PAGE_TITLE = "Выборы в Государственную думу (2026)"
# Same real UA convention as load_wikipedia_polls.py's own HEADERS --
# Wikipedia's API etiquette asks for a descriptive UA with contact info.
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}

DISPUTED_TERRITORY_REGIONS = {
    "ДНР", "ЛНР", "Республика Крым", "Запорожская область", "Херсонская область", "Севастополь",
}

WITHDRAWN_STATUS_RE = re.compile(r"выбыл", re.I)
SMART_VOTING_RE = re.compile(r"Умное голосование", re.I)


@dataclass(frozen=True)
class Candidate:
    party: str  # real party name as given, "" for a row with no party wikilink (rare, self-nominated)
    name: str
    status: str  # e.g. "зарегистрирован" (registered), "выбывший (после регистрации) кандидат" (withdrawn)
    withdrawn: bool
    smart_voting_endorsed: bool
    votes: int | None  # None until the real count is declared
    pct: float | None
    elected: bool = False  # True for the declared winner (see mark_elected): known even where no vote count has been published


@dataclass(frozen=True)
class Constituency:
    number: int
    name: str  # real parenthetical name, e.g. "Адыгейский"
    region: str  # real federal subject name, e.g. "Республика Адыгея"
    is_disputed_territory: bool
    candidates: list[Candidate] = field(default_factory=list)
    invalid_ballots: int | None = None
    turnout_pct: float | None = None


@dataclass(frozen=True)
class FederalDistrictPartyResult:
    """One real party's national federal-district (party-list) vote share
    -- see parse_federal_district_results. `pct` is the most recently
    published real snapshot for this party specifically (not every party
    gets restated at every later snapshot -- a small party's row can go
    stale at an earlier % of protocols counted than the page's overall
    latest column, see that function's own docstring), so `as_of_pct` is
    kept alongside it: the real "% of protocols counted" the `pct` value
    itself was published at, never assumed to equal the table's newest
    column just because that's the rightmost one for OTHER parties."""

    party: str
    pct: float | None
    as_of_pct: float | None  # real "% of protocols counted" this pct was published at


@dataclass(frozen=True)
class PartyNominationSummary:
    """One real party's own national candidacy funnel -- nominated ->
    (lost nominee status / registration refused / withdrew after
    registration) -> currently registered. Straight from the page's own
    top national summary table, never recomputed from the 225
    constituency tables (which is course-grained the same real number a
    different way and could drift from it)."""

    party: str
    nominated: int
    lost_nominee_status: int
    registration_refused: int
    withdrew_after_registration: int
    registered: int


def _get_with_retry(params: dict, attempts: int = 6) -> requests.Response:
    """Same real retry/backoff convention as load_wikipedia_polls.py's
    own get_with_retry -- reimplemented here rather than imported since
    that one's module-level API/SESSION are hardcoded to English
    Wikipedia, not ru.wikipedia.org."""
    delay = 5.0
    for attempt in range(attempts):
        try:
            resp = requests.get(API, params=params, headers=HEADERS, timeout=30)
        except requests.exceptions.ConnectionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2
            continue
        if resp.status_code != 429:
            resp.raise_for_status()
            return resp
        retry_after = resp.headers.get("Retry-After")
        wait = float(retry_after) if retry_after else delay
        time.sleep(wait)
        delay *= 2
    resp.raise_for_status()
    return resp


def fetch_wikitext() -> str | None:
    resp = _get_with_retry({"action": "parse", "page": PAGE_TITLE, "prop": "wikitext", "format": "json"})
    data = resp.json()
    if "error" in data:
        return None
    return data["parse"]["wikitext"]["*"]


def fetch_main_page_wikitext() -> str | None:
    """The main election article (MAIN_PAGE_TITLE), not the single-mandate-
    only results page -- carries the real federal-district (party-list)
    vote-share table (see parse_federal_district_results)."""
    resp = _get_with_retry({"action": "parse", "page": MAIN_PAGE_TITLE, "prop": "wikitext", "format": "json"})
    data = resp.json()
    if "error" in data:
        return None
    return data["parse"]["wikitext"]["*"]


def _strip_wikilink(text: str) -> str:
    return re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text).strip()


_NP5_TEMPLATE_RE = re.compile(r"\{\{Нп5\|(.*?)\}\}", re.S | re.I)


def _resolve_np5_template(text: str) -> str:
    """Real Wikipedia {{Нп5|russian name|alt display|lang code|foreign
    name}} template -- links a name to that person's foreign-language
    Wikipedia article when no Russian one exists yet for them (real,
    live example: District 7's own real candidate, Kutluguzhin, has no
    Russian Wikipedia article, only an English one). Real display text
    is the 2nd param if non-empty, else the 1st (the same real fallback
    the template itself uses) -- never the foreign-language 4th param,
    which isn't this app's own real Cyrillic-to-Latin transliteration.
    Param count is read off the actual text (split on "|"), not assumed
    fixed -- this template's own real usage varies it."""
    def repl(m: re.Match) -> str:
        params = m.group(1).split("|")
        name = params[0].strip() if params else ""
        alt = params[1].strip() if len(params) > 1 else ""
        return alt or name
    return _NP5_TEMPLATE_RE.sub(repl, text)


def _parse_vote_int(text: str) -> int | None:
    text = clean_cell(text).replace("\xa0", "").replace(" ", "")
    if not text or text in ("—", "-"):
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _parse_vote_pct(text: str) -> float | None:
    text = clean_cell(text).replace("\xa0", "").replace(" ", "").replace(",", ".").rstrip("%")
    if not text or text in ("—", "-"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_int(text: str) -> int | None:
    text = text.replace("\xa0", "").replace(" ", "")
    m = re.match(r"-?\d+", text)
    return int(m.group(0)) if m else None


def parse_nomination_summary(wikitext: str) -> list[PartyNominationSummary]:
    """The page's own top-level national summary table (party -> real
    nominated/lost-status/refused/withdrew/registered counts) -- the
    first "{| class="wikitable sortable" ... |}" block in the page,
    found by locating the table directly rather than assuming a fixed
    line offset. Reuses parse_table_rows (same as the per-constituency
    tables) rather than a hand-rolled cell splitter -- this table's own
    data rows use "||" same-line cell separators (unlike the
    constituency tables' one-cell-per-line convention), which only
    parse_table_rows already handles correctly.
    """
    m = re.search(r'\{\|\s*class="wikitable sortable".*?\n\|\}', wikitext, re.S)
    if not m:
        return []
    from ingestion.load_wikipedia_polls import parse_table_rows

    _header, rows = parse_table_rows(m.group(0))
    out: list[PartyNominationSummary] = []
    for row in rows:
        cells = [clean_cell(c) for c in row]
        cells = [c for c in cells if c]  # drops the empty-after-cleaning bgcolor swatch cell
        if len(cells) < 6:
            continue
        party = _strip_wikilink(cells[0])
        if party == "Итого":  # real "Total" row -- not a real party
            continue
        nominated, lost, refused, withdrew = (_parse_int(c) for c in cells[1:5])
        registered = _parse_int(cells[5])
        if None in (nominated, lost, refused, withdrew, registered):
            continue
        out.append(PartyNominationSummary(party, nominated, lost, refused, withdrew, registered))
    return out


def parse_federal_district_results(wikitext: str) -> list[FederalDistrictPartyResult]:
    """The real national federal-district (party-list) vote-share table --
    the party-list half of the Duma's mixed system, found only on the main
    election article (MAIN_PAGE_TITLE), not the single-mandate-only page
    this module otherwise scrapes (see that constant's own comment).
    Reuses parse_table_rows (same "||" same-line cell convention as
    parse_nomination_summary's own table).

    The page literally contains TWO "=== Федеральный округ ===" headings
    -- one under "== Избирательная система ==" (describing the voting
    mechanism, no data table) and the real one under "== Результаты =="
    (this function's actual target) -- so this always locates
    "== Результаты ==" first and only searches for the heading after it.

    Each header column beyond the first ("Партия") is its own real "при
    обработке N% протоколов" (at N% of protocols processed) snapshot; a
    party's own row can go stale at an EARLIER snapshot than the page's
    newest column (a small below-threshold party stops getting restated
    once it's no longer newsworthy, confirmed live: Party of Pensioners/
    Greens/Communists of Russia/Rodina/PPD all stop at the first, 79.08%
    column) -- so this always takes the LAST non-"—" cell in a party's own
    row, paired with THAT column's own real reporting percentage, never
    assumed to be the newest column just because that's true for the
    page's largest parties.

    Real seat counts are deliberately NOT computed here: as of 2026-09-25
    the page's own editors have explicitly NOT confirmed a seat
    allocation (see the hidden wikitext comment right after this same
    real section, listing several outlets' conflicting preliminary seat
    splits with the note "Подтверждающего среза для этих значений при
    обновлении не найдено" -- "no confirming source found for these
    values on update") -- computing one from these vote shares would be
    exactly the kind of fabricated-looking authoritative number this app
    never presents as real. Once Wikipedia's own editors settle on one, a
    later pass can parse it directly instead.
    """
    idx_results = wikitext.find("== Результаты ==")
    if idx_results == -1:
        return []
    idx_heading = wikitext.find("=== Федеральный округ ===", idx_results)
    if idx_heading == -1:
        return []
    idx_table = wikitext.find("{|", idx_heading)
    idx_table_end = wikitext.find("\n|}", idx_table)
    if idx_table == -1 or idx_table_end == -1:
        return []
    table_text = wikitext[idx_table:idx_table_end + 3]
    # The "|+ caption" line (real, present on this table) isn't a real
    # header/data cell -- parse_table_rows treats ANY "|"-prefixed line as
    # one, caption included, which would otherwise shift every real header
    # column (and this function's own as_of_pcts indexing built from it)
    # off by one, same real class of bug _parse_constituency_table already
    # guards against for its own caption line via _CAPTION_RE.
    table_text = re.sub(r"^\|\+.*$", "", table_text, count=1, flags=re.M)

    from ingestion.load_wikipedia_polls import parse_table_rows

    header, rows = parse_table_rows(table_text)
    as_of_pcts: list[float | None] = []
    for h in header[1:]:
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", h)
        as_of_pcts.append(float(m.group(1).replace(",", ".")) if m else None)

    out: list[FederalDistrictPartyResult] = []
    for row in rows:
        cleaned = [clean_cell(c) for c in row]
        cleaned = [c for c in cleaned if c]  # drops the empty bgcolor swatch cell
        if len(cleaned) < 2:
            continue
        party = cleaned[0]
        pct_cells = cleaned[1:]
        pct = None
        as_of = None
        for i in range(len(pct_cells) - 1, -1, -1):
            value = _parse_vote_pct(pct_cells[i])
            if value is not None:
                pct = value
                as_of = as_of_pcts[i] if i < len(as_of_pcts) else None
                break
        out.append(FederalDistrictPartyResult(party=party, pct=pct, as_of_pct=as_of))
    return out


@dataclass(frozen=True)
class FinalPartyResult:
    """One row of the CEC's own final ("Окончательные результаты") table on
    the main election article. `votes`/`pct` are the party-list vote (None
    for self-nominated candidates, who have no list); `list_seats` and
    `constituency_seats` are the two halves of the Duma's mixed system,
    `total_seats` their sum."""

    party: str
    votes: int | None
    pct: float | None
    list_seats: int | None
    constituency_seats: int
    total_seats: int


@dataclass(frozen=True)
class FinalTotals:
    valid_ballots: int | None
    invalid_ballots: int | None
    total_ballots_counted: int | None
    ballots_issued: int | None
    registered_voters: int | None
    turnout_pct: float | None


def _last_cell_text(line: str) -> str:
    """Text after the last "|" that isn't inside a {{...}}/[[...]] -- the
    cell's own value once any "align=right|"-style attribute prefix is
    dropped."""
    depth = 0
    last = -1
    i = 0
    while i < len(line):
        two = line[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
            i += 2
            continue
        if two in ("}}", "]]"):
            depth = max(0, depth - 1)
            i += 2
            continue
        if line[i] == "|" and depth == 0:
            last = i
        i += 1
    return line[last + 1:].strip()


def _final_party_name(raw: str) -> str:
    text = re.sub(r"\{\{nobr\|(.*?)\}\}", r"\1", raw)
    text = _strip_wikilink(text)
    return text.strip("«» ").strip()


def parse_final_results(wikitext: str) -> tuple[list[FinalPartyResult], FinalTotals | None]:
    """The CEC's own final results table (cited on the page to
    izbirkom.ru, announced 2026-09-25) under "== Результаты ==" on the
    main election article. Returns ([], None) if the page still carries
    only preliminary tables, so a caller never mistakes one for the other.
    The table's own rows are read cell-by-cell off the real wikitext, not
    recomputed -- seat counts are the CEC's own."""
    idx_results = wikitext.find("== Результаты ==")
    if idx_results == -1:
        return [], None
    idx_caption = wikitext.find("Окончательные результаты", idx_results)
    if idx_caption == -1:
        return [], None
    idx_table = wikitext.rfind("{|", idx_results, idx_caption)
    idx_end = wikitext.find("\n|}", idx_caption)
    if idx_table == -1 or idx_end == -1:
        return [], None
    rows_text = wikitext[idx_table:idx_end].split("\n|-")
    parties: list[FinalPartyResult] = []
    totals: dict[str, object] = {}
    for row in rows_text[1:]:
        lines = [ln for ln in row.strip().splitlines() if ln.startswith(("|", "!")) and not ln.startswith(("|-", "|+"))]
        if not lines:
            continue
        first = lines[0]
        if first.startswith("!scope"):
            label = _last_cell_text(first.lstrip("!").replace("!!", "|"))
            values = [_last_cell_text(ln) for ln in lines[1:]]
            if "Действительные" in label:
                totals["valid"] = _parse_int(values[0]) if values else None
            elif "Недействительные" in label:
                totals["invalid"] = _parse_int(values[0]) if values else None
            elif label.startswith("Всего") and "выданных" not in label:
                totals["total"] = _parse_int(values[0]) if values else None
            elif "Всего выданных" in label:
                totals["issued"] = _parse_int(values[0]) if values else None
            elif "число избирателей" in label:
                totals["electorate"] = _parse_int(values[0]) if values else None
                totals["turnout"] = _parse_vote_pct(values[1]) if len(values) > 1 else None
            continue
        cells = [_last_cell_text(ln) for ln in lines]
        # cells[0] is the colour swatch; the party name is cells[1]
        if len(cells) < 4:
            continue
        name = _final_party_name(cells[1])
        if not name:
            continue
        nums = [c for c in cells[2:]]
        if name == "Самовыдвижение":
            # no list vote: [list-vote colspan cell, constituency seats, ±, total seats, ±, %, ±]
            vals = [_parse_int(c) for c in nums if _parse_int(c) is not None]
            if len(vals) >= 2:
                parties.append(FinalPartyResult(name, None, None, None, vals[0], vals[1]))
            continue
        # Yabloko: list-vote cell is an empty colspan -- no ballot, skip.
        if _parse_int(nums[0]) is None:
            continue
        votes = _parse_int(nums[0])
        pct = _parse_vote_pct(nums[1])
        list_seats = _parse_int(nums[3])
        smd_seats = _parse_int(nums[5])
        total_seats = _parse_int(nums[7])
        if None in (votes, list_seats, smd_seats, total_seats):
            continue
        parties.append(FinalPartyResult(name, votes, pct, list_seats, smd_seats, total_seats))
    if not parties:
        return [], None
    return parties, FinalTotals(
        valid_ballots=totals.get("valid"), invalid_ballots=totals.get("invalid"),
        total_ballots_counted=totals.get("total"), ballots_issued=totals.get("issued"),
        registered_voters=totals.get("electorate"), turnout_pct=totals.get("turnout"),
    )


_CAPTION_RE = re.compile(r"\|\+\s*(.+?)\s*—\s*Округ\s*№\s*(\d+)\s*\(([^)]+)\)")


def _parse_constituency_table(number: int, section_text: str) -> Constituency | None:
    cap_m = _CAPTION_RE.search(section_text)
    if not cap_m:
        return None
    region = _strip_wikilink(cap_m.group(1)).rstrip("*").strip()
    name = cap_m.group(3).strip()
    is_disputed = region in DISPUTED_TERRITORY_REGIONS or _strip_wikilink(cap_m.group(1)).endswith("*")

    # The caption line ("|+ ...") isn't a real header/data row -- stripped
    # before parse_table_rows walks the table, so it never misaligns the
    # real header/data cell columns (parse_table_rows treats ANY "|"-
    # prefixed line as a cell, caption included, if left in).
    table_text = section_text[section_text.index("{|"):section_text.index("|}") + 2]
    table_text = _CAPTION_RE.sub("", table_text)

    from ingestion.load_wikipedia_polls import parse_table_rows

    _header, rows = parse_table_rows(table_text)
    candidates: list[Candidate] = []
    invalid_ballots = None
    turnout_pct = None
    for row in rows:
        cells = [c for c in row]
        if not cells:
            continue
        first_clean = clean_cell(cells[0])
        if "Недействительных бюллетеней" in first_clean:
            invalid_ballots = _parse_vote_int(cells[-2]) if len(cells) >= 2 else None
            continue
        if "Явка по округу" in first_clean:
            turnout_pct = _parse_vote_pct(cells[-1]) if cells else None
            continue
        # Real data row shape: [bgcolor swatch, party, candidate, status,
        # votes, pct] -- 6 cells. The bgcolor cell is always present but
        # empty of real text (just a template setting the swatch color),
        # so real column count is checked loosely (>=5) rather than
        # exactly 6, tolerating a genuinely missing swatch cell.
        if len(cells) < 5:
            continue
        if len(cells) >= 6:
            party_cell, name_cell, status_cell, votes_cell, pct_cell = cells[-5:]
        elif len(cells) == 5:
            # The districts that publish vote counts use a five-cell row with NO status column: [bgcolor swatch, party, candidate, votes, pct]. (Read as the six-cell shape
            # it put the party in the candidate's place and the candidate in the status column.)
            _swatch, party_cell, name_cell, votes_cell, pct_cell = cells
            status_cell = ""
        else:
            continue
        party = _strip_wikilink(clean_cell(party_cell))
        cand_name = _strip_wikilink(clean_cell(_resolve_np5_template(name_cell)))
        status = clean_cell(status_cell)
        if not cand_name:
            continue
        # Real withdrawn/struck-out candidates use two different real
        # signals on this page, not always both together: the status
        # cell's own text ("выбывший (после регистрации) кандидат") OR a
        # real <s>strikethrough</s> around the name/party cells with a
        # terser status code ("УСВК") that doesn't contain "выбыл" at
        # all (confirmed live -- District 13's own withdrawn independent
        # candidate uses exactly this second form) -- checked against the
        # RAW name_cell (before clean_cell strips the <s> tag along with
        # every other real HTML tag) since the cleaned text alone loses
        # that signal entirely.
        withdrawn = bool(WITHDRAWN_STATUS_RE.search(status)) or "<s>" in name_cell
        candidates.append(Candidate(
            party=party,
            name=cand_name,
            status=status,
            withdrawn=withdrawn,
            smart_voting_endorsed=bool(SMART_VOTING_RE.search(status)) or bool(SMART_VOTING_RE.search(name_cell)),
            votes=_parse_vote_int(votes_cell),
            pct=_parse_vote_pct(pct_cell),
        ))
    return Constituency(
        number=number, name=name, region=region, is_disputed_territory=is_disputed,
        candidates=candidates, invalid_ballots=invalid_ballots, turnout_pct=turnout_pct,
    )


def parse_constituencies(wikitext: str) -> list[Constituency]:
    """All 225 real single-mandate constituencies, each with its own real
    candidate roster (see Constituency/Candidate) -- discovered by
    walking the page's own real heading structure (=== Округ № N ===),
    never assuming a fixed count or hand-typed list, so a genuine future
    correction to the page (a redrawn district, a renumbering) is picked
    up automatically rather than silently missed."""
    outline = _heading_outline(wikitext)
    out: list[Constituency] = []
    for h in outline:
        # \s+ (not a literal space) -- confirmed live: the page
        # inconsistently uses a non-breaking space ("№\xa0N") vs a plain
        # one ("№ N") between headings, and Python's \s already matches
        # \xa0, so this one pattern covers both real forms.
        m = re.fullmatch(r"Округ\s+№\s+(\d+)", h["title"])
        if not m:
            continue
        number = int(m.group(1))
        section_text = wikitext[h["start"]:h["end"]]
        constituency = _parse_constituency_table(number, section_text)
        if constituency is not None:
            out.append(constituency)
    out.sort(key=lambda c: c.number)
    return out


# ---------------------------------------------------------------------------------------------------------------------------
# Elected single-mandate deputies
#
# The single-mandate results page above only carries vote counts for a minority of the 225 districts, and the CEC's own results
# site (cikrf.ru / vybory.izbirkom.ru) is unreachable from this app's network. Russian Wikipedia's list of the IX convocation's
# deputies has a table of everyone elected in a single-mandate district (its source: the CEC's 29 September 2026 resolution
# excluding the elected candidates from the party lists): district number, name, party. That gives every district's winner even
# where no vote count is published -- the winner is marked `elected`, never given invented vote numbers.
# ---------------------------------------------------------------------------------------------------------------------------
DEPUTIES_PAGE_TITLE = "Список депутатов Государственной думы Российской Федерации IX созыва"
DEPUTIES_SOURCE_URL = "https://ru.wikipedia.org/wiki/" + DEPUTIES_PAGE_TITLE.replace(" ", "_")


@dataclass(frozen=True)
class ElectedMember:
    number: int
    name: str   # "Фамилия Имя Отчество"
    party: str  # "" for a self-nominated winner


def fetch_deputies_wikitext() -> str | None:
    resp = _get_with_retry({"action": "parse", "page": DEPUTIES_PAGE_TITLE, "prop": "wikitext", "format": "json"})
    data = resp.json()
    if "error" in data:
        return None
    return data["parse"]["wikitext"]["*"]


def _plain_name(raw: str) -> str:
    text = re.sub(r"<[^>]*>|\{\{[^}]*\}\}", "", raw)
    piped = re.search(r"\[\[([^|\]]+)\|[^\]]+\]\]", text)
    if piped:   # the link's target is the full name (the shown text can be cut short: "[[Гартунг, Валерий|Гартун]]г")
        text = re.sub(r"\s*\([^)]*\)\s*$", "", piped.group(1))
    else:
        text = re.sub(r"\([^)]*\)\s*$", "", _strip_wikilink(text)).strip()   # a trailing "(З, ПРОСВ)" committee marker
    return re.sub(r"\s+", " ", text.replace(",", " ")).strip()


def parse_elected_members(wikitext: str) -> dict[int, ElectedMember]:
    """{district number: ElectedMember} from the "Избранные по одномандатным округам" table (rowspan-aware)."""
    from app.services.france_polling_client import parse_grid

    m = re.search(r"^==\s*Избранные по одномандатным округам\s*==\s*$", wikitext, re.M)
    if not m:
        return {}
    rest = wikitext[m.end():]
    start = rest.find("{|")
    end = rest.find("\n|}", start)
    if start < 0 or end < 0:
        return {}
    out: dict[int, ElectedMember] = {}
    for is_header, cells in parse_grid(rest[start: end + 3]):
        if is_header or len(cells) < 5 or not cells[0].strip().isdigit():
            continue
        party = _strip_wikilink(re.sub(r"<[^>]*>", "", cells[4])).strip()
        out[int(cells[0])] = ElectedMember(int(cells[0]), _plain_name(cells[3]), "" if party == "Самовыдвижение" else party)
    return out


def _norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.lower().replace("ё", "е").replace(",", " ")).strip()


def mark_elected(constituencies: list[Constituency], members: dict[int, ElectedMember]) -> tuple[list[Constituency], list[str]]:
    """Flags each constituency's declared winner: the candidate whose name matches the elected member (by full name, else by
    surname + first name). Returns (constituencies, warnings): a winner that matches no candidate, or that disagrees with the
    candidate who has the most published votes, is reported and NOT marked, so a mismatch is never silently papered over."""
    import dataclasses

    warnings: list[str] = []
    out = []
    for c in constituencies:
        member = members.get(c.number)
        if member is None:
            out.append(c)
            continue
        want = _norm_name(member.name)
        parts = want.split()
        matches = [i for i, cand in enumerate(c.candidates) if not cand.withdrawn and _norm_name(cand.name) == want]
        if not matches and len(parts) >= 2:
            matches = [i for i, cand in enumerate(c.candidates)
                       if not cand.withdrawn and _norm_name(cand.name).split()[:2] == parts[:2]]
        if not matches and len(parts) >= 3:   # a typo in the surname: fall back to first name + patronymic
            matches = [i for i, cand in enumerate(c.candidates)
                       if not cand.withdrawn and _norm_name(cand.name).split()[-2:] == parts[-2:]]
        if len(matches) != 1:
            warnings.append(f"district {c.number}: elected {member.name!r} matches {len(matches)} candidates")
            out.append(c)
            continue
        with_votes = [i for i, cand in enumerate(c.candidates) if cand.votes is not None]
        if with_votes and max(with_votes, key=lambda i: c.candidates[i].votes) != matches[0]:
            warnings.append(f"district {c.number}: elected {member.name!r} is not the candidate with the most published votes")
            out.append(c)
            continue
        cands = [dataclasses.replace(cand, elected=(i == matches[0])) for i, cand in enumerate(c.candidates)]
        out.append(dataclasses.replace(c, candidates=cands))
    return out, warnings
